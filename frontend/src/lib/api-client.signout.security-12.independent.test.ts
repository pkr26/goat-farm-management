/**
 * security-12, independent verification (round 2): a sign-out queued behind a
 * slow refresh on the edges the repair's own matrix leaves out.
 *
 * The repair starts every request's lifetime only once the auth-cookie lock
 * is granted (rawFetch's execute and requestLifetimeMs), so End shift's logout
 * keeps its full 15 s however long a slow refresh holds the lock. Two
 * neighbouring cases:
 * - an older tablet browser without AbortSignal.timeout and AbortSignal.any,
 *   where composeRequestSignal falls back to its own timer: that timer must
 *   start at the grant too;
 * - a refresh whose fetch ignores its abort signal (a broken polyfill or a
 *   wedged proxy): the flight still lets the lock go at its 20 s cap, and the
 *   queued sign-out is sent then.
 *
 * A small model of the API and the browser's cookie jar stands in for the
 * network (one family C: the refresh rotates C1 into C2 when the server hears
 * it; a logout revokes the presented cookie's family when heard and empties
 * the jar when answered). Like a browser, an aborted request's late answer is
 * dropped, and a request whose signal is already aborted never leaves.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** 17 Dec 2026, 11:30 IST: every timeline below starts here. */
const START = new Date("2026-12-17T06:00:00.000Z");
const WORKER = 7;
const RAVI_BEARER = "ravi-stale-grant";

function elapsed(): number {
  return Date.now() - START.getTime();
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Delivery =
  | { kind: "prompt" }
  | { kind: "after"; ms: number }
  /** The server committed; its answer never comes back. */
  | { kind: "lost" }
  /** The server committed; the fetch never settles, even when aborted. */
  | { kind: "deaf" };

interface Sent {
  route: string;
  at: number;
  cookie: string | null;
  authorization: string | null;
  abortedAt: number | null;
}

function farmApi() {
  const state = {
    jar: "C1" as string | null,
    sent: [] as Sent[],
    /** Requests made with an already-aborted signal: they never left. */
    unsent: [] as Array<{ route: string; at: number }>,
    revoked: new Set<string>(),
    serial: 1,
  };
  const plans = { refresh: [] as Delivery[], logout: [] as Delivery[] };

  function deliver(entry: Sent, signal: AbortSignal | null, delivery: Delivery, land: () => Response) {
    return new Promise<Response>((resolve, reject) => {
      let done = false;
      const arrive = () => {
        if (done) return;
        done = true;
        resolve(land());
      };
      if (delivery.kind !== "deaf") {
        signal?.addEventListener(
          "abort",
          () => {
            if (done) return;
            done = true;
            entry.abortedAt = elapsed();
            reject(signal.reason ?? new DOMException("The operation was aborted.", "AbortError"));
          },
          { once: true },
        );
      }
      if (delivery.kind === "after") setTimeout(arrive, delivery.ms);
      else if (delivery.kind === "prompt") arrive();
    });
  }

  const fetchStub = vi.fn((input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const route = String(input).split("?", 1)[0].replace(/^\/api\/auth\//, "");
    const signal = init?.signal ?? null;
    if (signal?.aborted) {
      state.unsent.push({ route, at: elapsed() });
      return Promise.reject(signal.reason ?? new DOMException("The operation was aborted.", "AbortError"));
    }
    const cookie = init?.credentials === "omit" ? null : state.jar;
    const entry: Sent = {
      route,
      at: elapsed(),
      cookie,
      authorization: new Headers(init?.headers).get("Authorization"),
      abortedAt: null,
    };
    state.sent.push(entry);
    if (route === "refresh") {
      const delivery = plans.refresh.shift() ?? { kind: "prompt" };
      // The server rotates the cookie when it hears the request.
      const next = cookie === null || state.revoked.has("C") ? null : `C${(state.serial += 1)}`;
      return deliver(entry, signal, delivery, () => {
        if (next === null) return json(401, { detail: "Invalid or expired refresh token" });
        state.jar = next;
        return json(200, {
          access_token: `${next}.grant`,
          token_type: "bearer",
          user: { id: WORKER, email: "ravi@farm.test", name: "Ravi" },
        });
      });
    }
    if (route === "logout") {
      const delivery = plans.logout.shift() ?? { kind: "prompt" };
      if (cookie !== null) state.revoked.add("C");
      return deliver(entry, signal, delivery, () => {
        state.jar = null;
        return new Response(null, { status: 204 });
      });
    }
    return Promise.resolve(json(401, { detail: "Could not validate credentials" }));
  });

  return {
    fetch: fetchStub,
    state,
    plans,
    rows: () => state.sent.map((entry) => [entry.route, entry.at, entry.authorization, entry.cookie]),
    of: (route: string) => state.sent.filter((entry) => entry.route === route),
  };
}

interface Box<T> {
  settled: boolean;
  value: T | undefined;
  at: number | null;
}

function track<T>(promise: Promise<T>): Box<T> {
  const box: Box<T> = { settled: false, value: undefined, at: null };
  void promise.then(
    (value) => {
      box.settled = true;
      box.value = value;
      box.at = elapsed();
    },
    () => {
      box.settled = true;
      box.at = elapsed();
    },
  );
  return box;
}

async function at(ms: number): Promise<void> {
  const now = elapsed();
  if (ms < now) throw new Error(`the timeline went backwards: ${ms} < ${now}`);
  await vi.advanceTimersByTimeAsync(ms - now);
}

/** A fresh API client and pending sign-out marker, as a page load has. */
async function openTab() {
  vi.resetModules();
  const api = await import("@/lib/api-client");
  const marker = await import("@/lib/pending-revocation");
  return { api, marker };
}

type Tab = Awaited<ReturnType<typeof openTab>>;

/** AuthProvider.signOut's durable revocation, by hand (revokeDurably, then
 *  the local teardown). */
function endShift(tab: Tab) {
  const marker = tab.marker.writePendingRevocation(WORKER);
  const endAttempt = tab.marker.beginPendingRevocationAttempt();
  const outcome = tab.api.logoutCurrentSession();
  tab.api.setAccessToken(null);
  return track(
    outcome
      .then((answer) => {
        if (answer === "definitive") tab.marker.clearPendingRevocation(marker);
        return answer;
      })
      .finally(endAttempt),
  );
}

/** Run AbortSignal.timeout on the faked clock (it is not fake-timer driven). */
function fakeTimeoutSignals(): void {
  vi.spyOn(AbortSignal, "timeout").mockImplementation((ms: number) => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(new DOMException("The operation timed out.", "TimeoutError")), ms);
    return controller.signal;
  });
}

/** An older browser: no AbortSignal.timeout and no AbortSignal.any, so
 *  composeRequestSignal arms its own timer. Returns the restore. */
function withoutNativeTimeoutSignals(): () => void {
  const timeout = Object.getOwnPropertyDescriptor(AbortSignal, "timeout");
  const any = Object.getOwnPropertyDescriptor(AbortSignal, "any");
  Object.defineProperty(AbortSignal, "timeout", { configurable: true, writable: true, value: undefined });
  Object.defineProperty(AbortSignal, "any", { configurable: true, writable: true, value: undefined });
  return () => {
    if (timeout) Object.defineProperty(AbortSignal, "timeout", timeout);
    if (any) Object.defineProperty(AbortSignal, "any", any);
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(START);
  // No Web Locks: the realm-local lock orders this tab's requests.
  vi.stubGlobal("navigator", undefined);
});

afterEach(async () => {
  await vi.advanceTimersByTimeAsync(240_000);
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("an older tablet browser without AbortSignal.timeout / AbortSignal.any", () => {
  it.each([
    ["answered at once", { kind: "prompt" } as Delivery, "definitive", null],
    ["whose answer is lost", { kind: "lost" } as Delivery, "transient", 35_000],
  ])(
    "End shift 1 s into a lost refresh: the logout (%s) is sent at 20 s and keeps 15 s from then",
    async (_label, logout, outcome, abortedAt) => {
      const restore = withoutNativeTimeoutSignals();
      try {
        const server = farmApi();
        vi.stubGlobal("fetch", server.fetch);
        const tab = await openTab();
        tab.api.setAccessToken(RAVI_BEARER, WORKER);
        server.plans.refresh.push({ kind: "lost" });
        server.plans.logout.push(logout);

        track(tab.api.refreshSessionDetailed());
        await at(1_000);
        const shift = endShift(tab);
        await at(19_999);
        expect(server.rows()).toEqual([["refresh", 0, null, "C1"]]);
        await at(20_000);
        expect(server.rows()).toEqual([
          ["refresh", 0, null, "C1"],
          ["logout", 20_000, `Bearer ${RAVI_BEARER}`, "C1"],
        ]);
        expect(server.state.unsent).toEqual([]);
        await at(34_999);
        expect(server.of("logout")[0].abortedAt).toBeNull();
        await at(35_000);
        expect(server.of("logout")[0].abortedAt).toBe(abortedAt);
        expect(shift.value).toBe(outcome);
        // The server heard the sign-out either way: Ravi's session is over.
        expect([...server.state.revoked]).toEqual(["C"]);
        expect(tab.marker.readPendingRevocation() === null).toBe(outcome === "definitive");
      } finally {
        restore();
      }
    },
  );
});

describe("a refresh whose fetch ignores its abort signal", () => {
  it("still lets the cookie lock go at its 20 s cap, and End shift's logout is sent then with its full 15 s", async () => {
    fakeTimeoutSignals();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(RAVI_BEARER, WORKER);
    server.plans.refresh.push({ kind: "deaf" });
    server.plans.logout.push({ kind: "lost" });

    const refresh = track(tab.api.refreshSessionDetailed());
    await at(1_000);
    const shift = endShift(tab);
    await at(10_000);
    expect(refresh.value).toEqual({ kind: "unavailable" });
    await at(19_999);
    expect(server.of("logout")).toEqual([]);
    await at(20_000);
    // No re-present once the tab signed out: only the logout follows.
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["logout", 20_000, `Bearer ${RAVI_BEARER}`, "C1"],
    ]);
    await at(34_999);
    expect(shift.settled).toBe(false);
    await at(35_000);
    expect(server.of("logout")[0].abortedAt).toBe(35_000);
    expect(shift.value).toBe("transient");
    expect([...server.state.revoked]).toEqual(["C"]);
    expect(server.state.unsent).toEqual([]);
  });
});
