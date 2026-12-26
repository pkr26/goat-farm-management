/**
 * security-12 (fe-session-transport-2): a slow refresh must not turn into a
 * stolen-session alarm.
 *
 * POST /api/auth/refresh rotates a one-time cookie. Before this fix the
 * request was aborted 10 s after it was sent: when the server had already
 * rotated the cookie, the browser never stored the new one, and the next
 * refresh presented the consumed cookie after the server's 3-second grace,
 * so the server revoked the whole session and raised its theft alarm.
 *
 * The stubbed fetch below is a small model of the server and of the
 * browser's cookie jar:
 * - each refresh presents the cookie the jar holds, and the server answers
 *   it at once: an unused cookie is consumed and gets a successor; a
 *   consumed one gets that same successor back while the successor is
 *   unused and the consumption is inside the grace, and otherwise the whole
 *   family is revoked (the alarm) and the answer is 401;
 * - the jar takes the successor only when the answer is delivered before
 *   the request is aborted, as a browser does with an aborted fetch;
 * - a delivery can be prompt, late, lost (it never arrives) or a reset (the
 *   connection drops after the server committed: a TypeError).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  apiFetch,
  REFRESH_TIMING_MS,
  refreshSessionDetailed,
  setAccessToken,
  setCurrentFarmId,
  setOnAuthFailure,
  type RefreshOutcome,
} from "./api-client";
import { clearPendingRevocation, writePendingRevocation } from "./pending-revocation";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText: `Status ${status}`,
    headers: { "Content-Type": "application/json" },
  });
}

/** An unsigned JWT: the client only reads the unverified `sub` claim. */
function jwtWithClaims(claims: Record<string, unknown>): string {
  const payload = globalThis
    .btoa(JSON.stringify(claims))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
  return `header.${payload}.signature`;
}

/** The access token the server hands out with refresh cookie `cookie`. */
function tokenFor(cookie: string, actorId = 1): string {
  return jwtWithClaims({ sub: String(actorId), jti: cookie });
}

function refreshBody(token: string, actorId = 1) {
  return {
    access_token: token,
    user: { id: actorId, email: `actor-${actorId}@example.test`, name: null },
  };
}

type Delivery =
  | { kind: "prompt" }
  | { kind: "after"; ms: number }
  | { kind: "lost" }
  | { kind: "reset" };

/** The server and the browser's cookie jar (see the file comment). */
function refreshServer({ graceMs = 30_000, actorId = 1 } = {}) {
  let jar = "C1";
  let serial = 1;
  const consumedAt = new Map<string, number>();
  const successorOf = new Map<string, string>();
  const state = {
    familyRevoked: false,
    /** The cookie each refresh presented, in order. */
    presented: [] as string[],
    /** Each refresh's abort signal, in order. */
    signals: [] as AbortSignal[],
    /** Every request path, in order. */
    paths: [] as string[],
  };
  const plan: Delivery[] = [];

  function answer(cookie: string): string | null {
    if (state.familyRevoked) return null;
    const consumed = consumedAt.get(cookie);
    if (consumed === undefined) {
      consumedAt.set(cookie, Date.now());
      serial += 1;
      const next = `C${serial}`;
      successorOf.set(cookie, next);
      return next;
    }
    const next = successorOf.get(cookie) ?? null;
    if (next !== null && Date.now() - consumed <= graceMs && !consumedAt.has(next)) {
      return next;
    }
    // A consumed cookie outside the grace: the stolen-session alarm.
    state.familyRevoked = true;
    return null;
  }

  const fetchStub = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    state.paths.push(path);
    if (path !== "/api/auth/refresh") {
      return Promise.resolve(jsonResponse(200, { ok: true }));
    }
    const signal = init?.signal ?? null;
    if (signal !== null) state.signals.push(signal);
    const cookie = jar;
    state.presented.push(cookie);
    // The server commits at once; only the delivery of its answer varies.
    const next = answer(cookie);
    const delivery = plan.shift() ?? { kind: "prompt" };
    return new Promise<Response>((resolve, reject) => {
      const deliver = () => {
        // An aborted request's answer is dropped, Set-Cookie included.
        if (signal?.aborted) return;
        if (next !== null) jar = next;
        resolve(
          next !== null
            ? jsonResponse(200, refreshBody(tokenFor(next, actorId), actorId))
            : jsonResponse(401, { detail: "Invalid or expired refresh token" }),
        );
      };
      signal?.addEventListener(
        "abort",
        () => reject(new DOMException("The operation was aborted.", "AbortError")),
        { once: true },
      );
      switch (delivery.kind) {
        case "prompt":
          deliver();
          break;
        case "after":
          setTimeout(deliver, delivery.ms);
          break;
        case "reset":
          reject(new TypeError("Failed to fetch"));
          break;
        case "lost":
          break;
      }
    });
  });

  return { fetch: fetchStub, plan, state, jar: () => jar };
}

/** Minimal FIFO Web Locks stand-in: a queued callback starts only once the
 *  previous holder has settled. */
function stubFifoLocks() {
  let tail = Promise.resolve<unknown>(undefined);
  const request = vi.fn(
    (_name: string, _options: LockOptions, callback: () => Promise<unknown>) => {
      const result = tail.then(callback);
      tail = result.then(
        () => undefined,
        () => undefined,
      );
      return result;
    },
  );
  vi.stubGlobal("navigator", { locks: { request } });
  return request;
}

/** Settles `promise` into a box the test can inspect while time is faked. */
function track<T>(promise: Promise<T>): { settled: boolean; value: T | undefined } {
  const box: { settled: boolean; value: T | undefined } = { settled: false, value: undefined };
  void promise.then((value) => {
    box.settled = true;
    box.value = value;
  });
  return box;
}

type Server = ReturnType<typeof refreshServer>;

/** The Authorization header the next protected request carries. */
async function nextAuthorization(server: Server): Promise<string | null> {
  await apiFetch("/api/buckets");
  const call = server.fetch.mock.calls.at(-1);
  return new Headers(call?.[1]?.headers).get("Authorization");
}

beforeEach(() => {
  vi.useFakeTimers();
  // No Web Locks unless a test stubs them: the realm-local lock orders it.
  vi.stubGlobal("navigator", undefined);
  setAccessToken(null);
  setCurrentFarmId(null);
  setOnAuthFailure(null);
  clearPendingRevocation();
});

afterEach(async () => {
  // Let every request reach its hard cap, and the refresh slot its release,
  // so nothing here holds the cookie lock into the next test.
  await vi.advanceTimersByTimeAsync(120_000);
  vi.useRealTimers();
  setAccessToken(null);
  setCurrentFarmId(null);
  setOnAuthFailure(null);
  clearPendingRevocation();
  vi.unstubAllGlobals();
});

describe("security-12: the caller's deadline and the request's lifetime", () => {
  it("keeps the published budgets: 10 s for the caller, 20 s for the request, 10 s for its re-present", () => {
    expect(REFRESH_TIMING_MS).toEqual({
      callerDeadline: 10_000,
      requestHardCap: 20_000,
      representHardCap: 10_000,
    });
  });

  it("answers 'unavailable' at 10 s while the request runs on, and installs a 200 that lands at 15 s", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    server.plan.push({ kind: "after", ms: 15_000 });

    const first = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(9_999);
    expect(first.settled).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(first.value).toEqual({ kind: "unavailable" });
    // The request was not abandoned: no abort, so its Set-Cookie can land.
    expect(server.state.signals[0].aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(5_000);
    expect(server.jar()).toBe("C2");
    // Same session, same actor: the late answer's token is installed.
    await expect(nextAuthorization(server)).resolves.toBe(`Bearer ${tokenFor("C2")}`);
    expect(server.state.presented).toEqual(["C1"]);
    expect(server.state.familyRevoked).toBe(false);
  });

  it("lets a refresh asked for at 11 s wait for that answer instead of presenting the cookie the server consumed", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    server.plan.push({ kind: "after", ms: 15_000 });

    const first = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(10_000);
    expect(first.value).toEqual({ kind: "unavailable" });

    await vi.advanceTimersByTimeAsync(1_000);
    const second = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(3_999);
    // Nothing else was sent while the rotated cookie may still arrive.
    expect(server.state.presented).toEqual(["C1"]);
    expect(second.settled).toBe(false);

    await vi.advanceTimersByTimeAsync(1);
    expect(second.value).toEqual({
      kind: "session",
      body: refreshBody(tokenFor("C2")),
    });
    expect(server.state.presented).toEqual(["C1"]);
    expect(server.state.familyRevoked).toBe(false);
  });

  it("re-presents an answer that never arrives once, inside the grace, so the session survives the next refresh", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    // The first answer is lost on the way back; the re-present's arrives.
    server.plan.push({ kind: "lost" });

    const first = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(10_000);
    expect(first.value).toEqual({ kind: "unavailable" });
    await vi.advanceTimersByTimeAsync(9_999);
    expect(server.state.signals[0].aborted).toBe(false);
    expect(server.state.presented).toEqual(["C1"]);

    await vi.advanceTimersByTimeAsync(1);
    // The 20 s hard cap ended the first request; the same cookie went out
    // again at once and got the very successor the server minted for it.
    expect(server.state.signals[0].aborted).toBe(true);
    expect(server.state.presented).toEqual(["C1", "C1"]);
    expect(server.jar()).toBe("C2");
    expect(server.state.familyRevoked).toBe(false);
    await expect(nextAuthorization(server)).resolves.toBe(`Bearer ${tokenFor("C2")}`);

    // The user's next action, long after the grace: the jar holds the
    // successor, so this is an ordinary rotation and not the alarm.
    await vi.advanceTimersByTimeAsync(20_000);
    const later = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(0);
    expect(later.value).toEqual({ kind: "session", body: refreshBody(tokenFor("C3")) });
    expect(server.state.presented).toEqual(["C1", "C1", "C2"]);
    expect(server.state.familyRevoked).toBe(false);
  });

  it("re-presents a connection dropped after the server committed at once, inside the same lock grant", async () => {
    const lockRequest = stubFifoLocks();
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    server.plan.push({ kind: "reset" });

    const outcome = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(0);

    expect(outcome.value).toEqual({ kind: "session", body: refreshBody(tokenFor("C2")) });
    expect(server.state.presented).toEqual(["C1", "C1"]);
    expect(lockRequest).toHaveBeenCalledTimes(1);
    expect(server.jar()).toBe("C2");
    expect(server.state.familyRevoked).toBe(false);
  });

  it("re-presents only once: two dropped connections leave the caller 'unavailable'", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    server.plan.push({ kind: "reset" }, { kind: "reset" });

    const outcome = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(0);

    expect(outcome.value).toEqual({ kind: "unavailable" });
    expect(server.state.presented).toEqual(["C1", "C1"]);
    await expect(nextAuthorization(server)).resolves.toBe(`Bearer ${tokenFor("C0")}`);
  });

  it("does not re-present a server error: 5xx is an answer, not a lost one", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) =>
      String(input) === "/api/auth/refresh"
        ? jsonResponse(503, { detail: "deploying" })
        : jsonResponse(200, { ok: true }),
    );
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken(tokenFor("C0"));

    const outcome = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(0);

    expect(outcome.value).toEqual({ kind: "unavailable" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("leaves no timer behind once a refresh is answered in time", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));

    const outcome = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(0);

    expect(outcome.value).toEqual({ kind: "session", body: refreshBody(tokenFor("C2")) });
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("security-12: what a late answer may change", () => {
  it("ignores a late refusal: the session stays installed and nobody is signed out", async () => {
    const failure = vi.fn();
    setOnAuthFailure(failure);
    setAccessToken(tokenFor("C0"));
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === "/api/auth/refresh"
        ? new Promise<Response>((resolve, reject) => {
            init?.signal?.addEventListener("abort", () =>
              reject(new DOMException("The operation was aborted.", "AbortError")),
            );
            setTimeout(() => resolve(jsonResponse(401, { detail: "expired" })), 15_000);
          })
        : Promise.resolve(jsonResponse(200, { ok: true })),
    );
    vi.stubGlobal("fetch", fetchMock);

    const outcome = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(10_000);
    expect(outcome.value).toEqual({ kind: "unavailable" });
    await vi.advanceTimersByTimeAsync(5_000);

    // The next refresh hears the refusal for itself.
    expect(failure).not.toHaveBeenCalled();
    await apiFetch("/api/buckets");
    expect(new Headers(fetchMock.mock.calls.at(-1)?.[1]?.headers).get("Authorization")).toBe(
      `Bearer ${tokenFor("C0")}`,
    );
  });

  it("does not sign a signed-out tab back in with a late answer", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    server.plan.push({ kind: "after", ms: 15_000 });

    track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(12_000);
    setAccessToken(null);
    await vi.advanceTimersByTimeAsync(3_000);

    // The browser still stored the rotated cookie (that is what the lock
    // protects), but the tab holds no token.
    expect(server.jar()).toBe("C2");
    await expect(nextAuthorization(server)).resolves.toBeNull();
  });

  it("does not install a late answer for another account, and signs nobody out over it", async () => {
    const failure = vi.fn();
    setOnAuthFailure(failure);
    const server = refreshServer({ actorId: 2 });
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0", 1));
    server.plan.push({ kind: "after", ms: 15_000 });

    track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(15_000);

    expect(failure).not.toHaveBeenCalled();
    await expect(nextAuthorization(server)).resolves.toBe(`Bearer ${tokenFor("C0", 1)}`);
  });

  it("does not install a late answer while a sign-out is waiting to reach the server", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    server.plan.push({ kind: "after", ms: 15_000 });

    track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(12_000);
    writePendingRevocation(1);
    await vi.advanceTimersByTimeAsync(3_000);

    await expect(nextAuthorization(server)).resolves.toBe(`Bearer ${tokenFor("C0")}`);
  });

  it("does not install a late answer when no session was signed in (a launch nobody waits on any more)", async () => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    server.plan.push({ kind: "after", ms: 15_000 });

    const launch = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(15_000);

    expect(launch.value).toEqual({ kind: "unavailable" });
    expect(server.jar()).toBe("C2");
    await expect(nextAuthorization(server)).resolves.toBeNull();
    // The next refresh (a later task: one in the same task shares the
    // answer just decided) presents the cookie that landed.
    await vi.advanceTimersByTimeAsync(1);
    const next = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(0);
    expect(next.value).toEqual({ kind: "session", body: refreshBody(tokenFor("C3")) });
    expect(server.state.presented).toEqual(["C1", "C2"]);
  });

  it.each([
    ["a sign-out became pending", () => void writePendingRevocation(1)],
    ["the tab signed out", () => setAccessToken(null)],
  ])("does not re-present once %s", async (_label, change) => {
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    setAccessToken(tokenFor("C0"));
    server.plan.push({ kind: "lost" });

    track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(12_000);
    change();
    await vi.advanceTimersByTimeAsync(8_000);

    expect(server.state.signals[0].aborted).toBe(true);
    expect(server.state.presented).toEqual(["C1"]);
  });
});

describe("security-12: the app launch's retry 750 ms later", () => {
  it.each([
    ["the old 3-second grace", 3_000],
    ["the 30-second grace", 30_000],
  ])("joins the slow answer instead of replaying the consumed cookie (server with %s)", async (_label, graceMs) => {
    const server = refreshServer({ graceMs });
    vi.stubGlobal("fetch", server.fetch);
    server.plan.push({ kind: "after", ms: 15_000 });

    // AuthProvider's bootstrap: a refresh, and on "unavailable" another
    // one 750 ms later.
    const firstAttempt = track(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(10_000);
    expect(firstAttempt.value).toEqual({ kind: "unavailable" });
    await vi.advanceTimersByTimeAsync(750);
    const secondAttempt = track<RefreshOutcome>(refreshSessionDetailed());
    await vi.advanceTimersByTimeAsync(4_250);

    expect(secondAttempt.value).toEqual({
      kind: "session",
      body: refreshBody(tokenFor("C2")),
    });
    expect(server.state.presented).toEqual(["C1"]);
    expect(server.state.familyRevoked).toBe(false);
  });

  it("gives up on a black-holed link by 30 s, no later than the three 10 s tries did before", async () => {
    // Nothing ever answers. The launch's three tries, 750 ms apart, all wait
    // on the one flight (its request, then its re-present), so the PIN pad
    // or the sign-in page appears at 30 s (it was 31.5 s), not after three
    // flights queued one behind another.
    const server = refreshServer();
    vi.stubGlobal("fetch", server.fetch);
    server.plan.push({ kind: "lost" }, { kind: "lost" });

    const startedAt = Date.now();
    let attempts = 0;
    let outcome: RefreshOutcome = { kind: "unavailable" };
    const launch = (async () => {
      for (let attempt = 0; attempt < 3; attempt += 1) {
        attempts += 1;
        outcome = await refreshSessionDetailed();
        if (outcome.kind !== "unavailable") break;
        if (attempt < 2) await new Promise((resolve) => setTimeout(resolve, 750));
      }
      return Date.now() - startedAt;
    })();
    await vi.advanceTimersByTimeAsync(29_999);
    expect(server.state.presented).toEqual(["C1", "C1"]);
    await vi.advanceTimersByTimeAsync(1);

    await expect(launch).resolves.toBe(30_000);
    expect(attempts).toBe(3);
    expect(outcome).toEqual({ kind: "unavailable" });
    expect(server.state.presented).toEqual(["C1", "C1"]);
  });
});
