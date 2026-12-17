/**
 * security-12, independent verification (fe-session-transport-2). Written
 * without the implementer's reasoning.
 *
 * A small model of the API and of the browser's cookie jar stands in for the
 * network. The server commits a refresh the moment it is asked: an unused
 * cookie is consumed and gets a successor; a consumed one gets that same
 * successor back while the successor is unused and the consumption is inside
 * the server's grace; anything else revokes the family and raises the
 * stolen-session alarm (auth.refresh.family_revoked). The answer's delivery,
 * Set-Cookie included, can be prompt, late, lost, a reset, or headers whose
 * body then stalls. Like a browser, the jar drops an answer whose request was
 * aborted first, and a request whose signal is already aborted never leaves.
 *
 * Aimed at what the implementer's own tests leave out:
 * - the finding's scenario end to end through apiFetch: a 401, the caller's
 *   transient error at 10 s, the query's retry a second later;
 * - two tabs of one browser (two instances of the module, one Web Lock, one
 *   jar): the second tab must present the rotated cookie, never the
 *   consumed one;
 * - a sign-out (End shift) while a slow refresh holds the cookie lock: its
 *   logout must still reach the server, after the rotated cookie landed;
 * - deadlines counted from the lock grant and from each join;
 * - what is re-presented (only a lost answer), a body that stalls after its
 *   headers, and a cookie write queued behind the flight;
 * - a late answer after a newer session of the same worker, a sign-in queued
 *   behind a late answer, and the timers a settled flight leaves behind.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "./api-client";
import { ApiError, type RefreshOutcome } from "./api-client";
import {
  clearPendingRevocation,
  readPendingRevocation,
  writePendingRevocation,
} from "@/lib/pending-revocation";

type ApiModule = typeof api;

/** 17 Dec 2026, 11:30 IST: the clock every timeline below starts from. */
const START = new Date("2026-12-17T06:00:00.000Z");
const WORKER = 7;

/** An unsigned JWT: the client reads only the unverified `sub` claim. */
function jwt(claims: Record<string, unknown>): string {
  const payload = globalThis
    .btoa(JSON.stringify(claims))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
  return `header.${payload}.signature`;
}

/** The access token the server mints along with refresh cookie `cookie`. */
function accessFor(cookie: string, actorId = WORKER): string {
  return jwt({ sub: String(actorId), cookie });
}

/** The worker's access token, expired after 30 idle minutes. */
const STALE = accessFor("C0");

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** What a refresh caller receives for cookie `cookie`'s answer. */
function sessionBody(cookie: string, actorId = WORKER) {
  return {
    access_token: accessFor(cookie, actorId),
    user: { id: actorId, email: `worker${actorId}@farm.test`, name: null },
  };
}

/** The API's TokenOut for that answer. */
function tokenOut(cookie: string, actorId = WORKER) {
  return { ...sessionBody(cookie, actorId), token_type: "bearer" };
}

type Delivery =
  | { kind: "prompt" }
  | { kind: "after"; ms: number }
  /** The server committed; its answer never comes back. */
  | { kind: "lost" }
  /** The server committed; the connection then dropped (TypeError). */
  | { kind: "reset" }
  /** Headers (and Set-Cookie) arrive at once; the body never completes. */
  | { kind: "stall-body" }
  /** Not the API's rotation at all: a proxy, an edge or a portal answered. */
  | { kind: "canned"; status: number; contentType: string; body: string };

interface Sent {
  path: string;
  /** Milliseconds since START. */
  at: number;
  cookie: string | null;
  authorization: string | null;
  signal: AbortSignal | null;
}

/** The API and the browser's cookie jar (see the file comment). */
function farmApi({ graceMs = 30_000, actorId = WORKER } = {}) {
  const state = {
    jar: "C1" as string | null,
    sent: [] as Sent[],
    /** auth.refresh.family_revoked events (the stolen-session alarm). */
    alarms: 0,
    revokedFamilies: new Set<string>(),
  };
  const familyOf = new Map<string, string>([["C1", "C"]]);
  const serials = new Map<string, number>([["C", 1]]);
  const consumedAt = new Map<string, number>();
  const successorOf = new Map<string, string>();
  const minted = new Set<string>();
  const refreshPlan: Delivery[] = [];
  const loginPlan: Delivery[] = [];

  const elapsed = () => Date.now() - START.getTime();

  function mint(family: string): string {
    const serial = (serials.get(family) ?? 0) + 1;
    serials.set(family, serial);
    const cookie = `${family}${serial}`;
    familyOf.set(cookie, family);
    minted.add(accessFor(cookie, actorId));
    return cookie;
  }

  /** POST /api/auth/refresh on the server, committed at once. */
  function rotate(cookie: string | null): string | null {
    if (cookie === null) return null;
    const family = familyOf.get(cookie);
    if (family === undefined || state.revokedFamilies.has(family)) return null;
    const consumed = consumedAt.get(cookie);
    if (consumed === undefined) {
      consumedAt.set(cookie, Date.now());
      const next = mint(family);
      successorOf.set(cookie, next);
      return next;
    }
    const next = successorOf.get(cookie);
    if (next !== undefined && Date.now() - consumed <= graceMs && !consumedAt.has(next)) {
      return next;
    }
    state.revokedFamilies.add(family);
    state.alarms += 1;
    return null;
  }

  /** Deliver `land()` (which applies the answer's Set-Cookie) as planned,
   *  unless the request is aborted first. */
  function deliver(
    signal: AbortSignal | null,
    delivery: Delivery,
    land: () => Response,
  ): Promise<Response> {
    return new Promise<Response>((resolve, reject) => {
      let done = false;
      const arrive = () => {
        if (done || signal?.aborted) return;
        done = true;
        resolve(land());
      };
      signal?.addEventListener(
        "abort",
        () => {
          if (done) return;
          done = true;
          reject(new DOMException("The operation was aborted.", "AbortError"));
        },
        { once: true },
      );
      switch (delivery.kind) {
        case "after":
          setTimeout(arrive, delivery.ms);
          break;
        case "lost":
          break;
        case "reset":
          done = true;
          reject(new TypeError("Failed to fetch"));
          break;
        default:
          arrive();
      }
    });
  }

  /** A 200 whose headers landed and whose body never completes (it fails
   *  only when the request is aborted, as a browser's does). */
  function stalledBody(signal: AbortSignal | null): Response {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        signal?.addEventListener(
          "abort",
          () => controller.error(new DOMException("The operation was aborted.", "AbortError")),
          { once: true },
        );
      },
    });
    return new Response(body, { status: 200, headers: { "Content-Type": "application/json" } });
  }

  function refresh(cookie: string | null, signal: AbortSignal | null): Promise<Response> {
    const delivery = refreshPlan.shift() ?? { kind: "prompt" };
    if (delivery.kind === "canned") {
      return Promise.resolve(
        new Response(delivery.body, {
          status: delivery.status,
          headers: { "Content-Type": delivery.contentType },
        }),
      );
    }
    const next = rotate(cookie);
    if (delivery.kind === "stall-body") {
      if (next !== null) state.jar = next;
      return Promise.resolve(stalledBody(signal));
    }
    return deliver(signal, delivery, () => {
      if (next === null) return json(401, { detail: "Invalid or expired refresh token" });
      state.jar = next;
      return json(200, tokenOut(next, actorId));
    });
  }

  const fetchStub = vi.fn((input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = String(input);
    const signal = init?.signal ?? null;
    // A request whose signal is already aborted never leaves the browser.
    if (signal?.aborted) {
      return Promise.reject(
        signal.reason ?? new DOMException("The operation was aborted.", "AbortError"),
      );
    }
    const authorization = new Headers(init?.headers).get("Authorization");
    const cookie = init?.credentials === "omit" ? null : state.jar;
    state.sent.push({ path, at: elapsed(), cookie, authorization, signal });
    if (path === "/api/auth/refresh") return refresh(cookie, signal);
    if (path === "/api/auth/logout") {
      // Logout is a family boundary: the cookie's whole family is revoked.
      const family = cookie === null ? undefined : familyOf.get(cookie);
      if (family !== undefined) state.revokedFamilies.add(family);
      return deliver(signal, { kind: "prompt" }, () => {
        state.jar = null;
        return new Response(null, { status: 204 });
      });
    }
    if (path === "/api/auth/login" || path === "/api/auth/worker-login") {
      const next = mint("D");
      return deliver(signal, loginPlan.shift() ?? { kind: "prompt" }, () => {
        state.jar = next;
        return json(200, tokenOut(next, actorId));
      });
    }
    // Any protected read: a token the server minted works, the stale one is 401.
    const bearer = authorization?.replace(/^Bearer /, "") ?? null;
    return Promise.resolve(
      bearer !== null && minted.has(bearer)
        ? json(200, { ok: true })
        : json(401, { detail: "Could not validate credentials" }),
    );
  });

  return {
    fetch: fetchStub,
    state,
    refreshPlan,
    loginPlan,
    /** The cookie each POST /api/auth/refresh presented, in order. */
    presented: () =>
      state.sent.filter((entry) => entry.path === "/api/auth/refresh").map((entry) => entry.cookie),
    paths: () => state.sent.map((entry) => entry.path),
    sentAt: (path: string) => state.sent.filter((entry) => entry.path === path).map((entry) => entry.at),
  };
}

/** One origin-wide Web Lock shared by every tab: FIFO, a queued callback
 *  starts only once the previous holder settled. */
function oneWebLockForTheOrigin() {
  let tail: Promise<unknown> = Promise.resolve();
  const request = vi.fn(
    (_name: string, _options: LockOptions, callback: () => Promise<unknown>) => {
      const run = tail.then(() => callback());
      tail = run.then(
        () => undefined,
        () => undefined,
      );
      return run;
    },
  );
  vi.stubGlobal("navigator", { locks: { request } });
  return request;
}

/** Route AbortSignal.timeout through the faked setTimeout (it is not
 *  fake-timer driven), so a request budget runs on the test's clock. */
function fakeTimeoutSignals(): void {
  vi.spyOn(AbortSignal, "timeout").mockImplementation((ms: number) => {
    const controller = new AbortController();
    setTimeout(
      () => controller.abort(new DOMException("The operation timed out.", "TimeoutError")),
      ms,
    );
    return controller.signal;
  });
}

interface Box<T> {
  settled: boolean;
  value: T | undefined;
  error: unknown;
}

function track<T>(promise: Promise<T>): Box<T> {
  const box: Box<T> = { settled: false, value: undefined, error: undefined };
  promise.then(
    (value) => {
      box.settled = true;
      box.value = value;
    },
    (error: unknown) => {
      box.settled = true;
      box.error = error;
    },
  );
  return box;
}

/** Move the faked clock to `ms` after START. */
async function at(ms: number): Promise<void> {
  const now = Date.now() - START.getTime();
  if (ms < now) throw new Error(`the timeline went backwards: ${ms} < ${now}`);
  await vi.advanceTimersByTimeAsync(ms - now);
}

/** Another tab of the same browser: a fresh instance of the module. */
async function openTab(): Promise<ApiModule> {
  vi.resetModules();
  return await import("./api-client");
}

const SESSION_C2 = { kind: "session", body: sessionBody("C2") } as const;

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(START);
  // No Web Locks unless a test stubs them: the realm-local lock orders it.
  vi.stubGlobal("navigator", undefined);
  api.setAccessToken(null);
  api.setCurrentFarmId(null);
  api.setOnAuthFailure(null);
  clearPendingRevocation();
});

afterEach(async () => {
  // Every request reaches its cap and every flight lets the lock go.
  await vi.advanceTimersByTimeAsync(180_000);
  vi.useRealTimers();
  api.setAccessToken(null);
  api.setCurrentFarmId(null);
  api.setOnAuthFailure(null);
  clearPendingRevocation();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("the finding's scenario, end to end through apiFetch", () => {
  it.each([
    ["the shipped 30 s grace", 30_000],
    ["an older API's 3 s grace", 3_000],
  ])(
    "a 401 on the shed tablet with %s: a transient 401 at 10 s, the query's retry waits for the slow answer, nobody is signed out",
    async (_label, graceMs) => {
      const server = farmApi({ graceMs });
      vi.stubGlobal("fetch", server.fetch);
      const failure = vi.fn();
      api.setOnAuthFailure(failure);
      api.setAccessToken(STALE, WORKER);
      server.refreshPlan.push({ kind: "after", ms: 15_000 });

      const first = track(api.apiFetch("/api/tasks"));
      await at(9_999);
      expect(first.settled).toBe(false);
      await at(10_000);
      expect(first.error).toBeInstanceOf(ApiError);
      expect((first.error as ApiError).status).toBe(401);
      expect(failure).not.toHaveBeenCalled();

      // TanStack Query's single retry, about a second later.
      await at(11_000);
      const retry = track(api.apiFetch<{ ok: boolean }>("/api/tasks"));
      await at(14_999);
      expect(retry.settled).toBe(false);
      await at(15_000);
      expect(retry.value).toEqual({ ok: true });
      expect(server.state.sent.at(-1)?.authorization).toBe(`Bearer ${accessFor("C2")}`);
      // One refresh only: the retry never presented the consumed cookie.
      expect(server.presented()).toEqual(["C1"]);
      expect(server.state.alarms).toBe(0);
      expect(failure).not.toHaveBeenCalled();
    },
  );

  it("a lost answer: re-presented at 20 s inside the grace; the worker's next tap a minute later just works", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const failure = vi.fn();
    api.setOnAuthFailure(failure);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "lost" }, { kind: "prompt" });

    const first = track(api.apiFetch("/api/tasks"));
    await at(10_000);
    expect((first.error as ApiError).status).toBe(401);
    await at(20_000);
    // The same consumed cookie went out once more and got the successor.
    expect(server.presented()).toEqual(["C1", "C1"]);
    expect(server.sentAt("/api/auth/refresh")).toEqual([0, 20_000]);
    expect(server.state.jar).toBe("C2");

    // Long past the grace, the next tap needs no refresh at all: the late
    // answer's token was installed into the same session.
    await at(70_000);
    await expect(api.apiFetch("/api/tasks")).resolves.toEqual({ ok: true });
    expect(server.state.sent.at(-1)?.authorization).toBe(`Bearer ${accessFor("C2")}`);
    // And the jar's cookie rotates normally.
    await expect(api.refreshSessionDetailed()).resolves.toEqual({
      kind: "session",
      body: sessionBody("C3"),
    });
    expect(server.presented()).toEqual(["C1", "C1", "C2"]);
    expect(server.state.alarms).toBe(0);
    expect(failure).not.toHaveBeenCalled();
  });

  it("a connection reset just after the server rotated: the request is answered with the successor in the same breath", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "reset" });

    const request = track(api.apiFetch<{ ok: boolean }>("/api/tasks"));
    await at(0);
    expect(request.value).toEqual({ ok: true });
    expect(server.presented()).toEqual(["C1", "C1"]);
    expect(server.state.alarms).toBe(0);
  });
});

describe("two tabs of one browser: one Web Lock, one cookie jar", () => {
  it.each([
    ["asks 2 s in", 2_000],
    ["asks at 12 s, after the first tab's caller gave up", 12_000],
  ])(
    "a second tab that %s waits for the first tab's slow answer and presents the rotated cookie (an older API's 3 s grace)",
    async (_label, secondAskAt) => {
      oneWebLockForTheOrigin();
      const server = farmApi({ graceMs: 3_000 });
      vi.stubGlobal("fetch", server.fetch);
      const tabA = await openTab();
      const tabB = await openTab();
      const failures = { a: vi.fn(), b: vi.fn() };
      tabA.setOnAuthFailure(failures.a);
      tabB.setOnAuthFailure(failures.b);
      tabA.setAccessToken(STALE, WORKER);
      tabB.setAccessToken(STALE, WORKER);
      server.refreshPlan.push({ kind: "after", ms: 15_000 });

      const a = track(tabA.refreshSessionDetailed());
      await at(secondAskAt);
      const b = track(tabB.refreshSessionDetailed());
      await at(14_999);
      // Nothing else went out while the rotated cookie could still arrive.
      expect(server.presented()).toEqual(["C1"]);
      await at(15_000);

      expect(a.value).toEqual({ kind: "unavailable" });
      expect(b.value).toEqual({ kind: "session", body: sessionBody("C3") });
      expect(server.presented()).toEqual(["C1", "C2"]);
      expect(server.sentAt("/api/auth/refresh")).toEqual([0, 15_000]);
      expect(server.state.alarms).toBe(0);
      expect(failures.a).not.toHaveBeenCalled();
      expect(failures.b).not.toHaveBeenCalled();
    },
  );

  it("a lost answer: the second tab presents the successor the first tab's re-present brought back", async () => {
    oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    tabA.setAccessToken(STALE, WORKER);
    tabB.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "lost" }, { kind: "after", ms: 3_000 });

    track(tabA.refreshSessionDetailed());
    await at(5_000);
    const b = track(tabB.refreshSessionDetailed());
    await at(22_999);
    expect(server.presented()).toEqual(["C1", "C1"]);
    await at(23_000);
    expect(server.presented()).toEqual(["C1", "C1", "C2"]);
    expect(server.sentAt("/api/auth/refresh")).toEqual([0, 20_000, 23_000]);
    expect(b.value).toEqual({ kind: "session", body: sessionBody("C3") });
    expect(server.state.alarms).toBe(0);
  });

  it("a sign-out in the other tab while the answer is lost: no re-present, and that tab's logout goes out once the lock is let go", async () => {
    oneWebLockForTheOrigin();
    fakeTimeoutSignals();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    tabA.setAccessToken(STALE, WORKER);
    tabB.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "lost" });

    track(tabA.refreshSessionDetailed());
    await at(12_000);
    // Tab B's End shift: the marker (shared storage), its logout, its teardown.
    writePendingRevocation(WORKER);
    const logout = track(tabB.logoutCurrentSession());
    tabB.setAccessToken(null);
    await at(19_999);
    expect(server.paths()).toEqual(["/api/auth/refresh"]);
    await at(20_000);

    // The marker stopped tab A's re-present; tab B's logout followed at once.
    expect(server.presented()).toEqual(["C1"]);
    expect(server.paths()).toEqual(["/api/auth/refresh", "/api/auth/logout"]);
    expect(logout.value).toBe("definitive");
    expect(server.state.revokedFamilies.has("C")).toBe(true);
    expect(server.state.alarms).toBe(0);
  });
});

describe("a sign-out (End shift) while a slow refresh holds the cookie lock", () => {
  it.each([
    ["6 s into a refresh answered at 15 s", 6_000, { kind: "after", ms: 15_000 } as Delivery],
    ["1 s into a refresh answered at 18 s", 1_000, { kind: "after", ms: 18_000 } as Delivery],
    ["1 s into a refresh whose answer is lost", 1_000, { kind: "lost" } as Delivery],
  ])(
    "a sign-out %s still reaches the server, after the rotated cookie had its chance to land",
    async (_label, signOutAt, delivery) => {
      fakeTimeoutSignals();
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      const failure = vi.fn();
      api.setOnAuthFailure(failure);
      api.setAccessToken(STALE, WORKER);
      server.refreshPlan.push(delivery);

      const refresh = track(api.refreshSessionDetailed());
      await at(signOutAt);
      // AuthProvider.signOut: the durable marker, the logout fired while the
      // bearer is still installed, then the local teardown.
      const marker = writePendingRevocation(WORKER);
      const logout = track(api.logoutCurrentSession());
      api.setAccessToken(null);
      await at(60_000);

      expect(refresh.value).toEqual({ kind: "unavailable" });
      // The logout reached the server, and only after the refresh (whose
      // rotated cookie it must present) was done with the lock.
      expect(server.paths()).toEqual(["/api/auth/refresh", "/api/auth/logout"]);
      expect(logout.value).toBe("definitive");
      expect(server.state.revokedFamilies.has("C")).toBe(true);
      expect(server.state.jar).toBeNull();
      // The marker is signOut's to clear on this definitive answer.
      expect(readPendingRevocation()?.raw).toBe(marker.raw);
      expect(server.state.alarms).toBe(0);
      expect(failure).not.toHaveBeenCalled();
    },
  );
});

describe("a shift handover while a slow refresh holds the cookie lock", () => {
  it("revokes the old worker's family before the next worker's PIN sign-in replaces the cookie", async () => {
    fakeTimeoutSignals();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "lost" });

    // The tablet wakes after 30 idle minutes: the board's read refreshes.
    track(api.refreshSessionDetailed());
    await at(1_000);
    // Ravi's End shift, as AuthProvider.signOut does it (revokeDurably).
    const marker = writePendingRevocation(WORKER);
    const ended = track(
      api.logoutCurrentSession().then((outcome) => {
        if (outcome === "definitive") clearPendingRevocation(marker);
        return outcome;
      }),
    );
    api.setAccessToken(null);
    // Lakshmi takes the tablet and types her PIN: the PIN pad first settles
    // the pending sign-out, then signs her in.
    await at(5_000);
    const pinSignIn = track(
      (async () => {
        await api.settlePendingRevocation();
        return api.apiFetch<{ access_token: string }>("/api/auth/worker-login", {
          method: "POST",
          body: JSON.stringify({ farm_id: 1, membership_id: 2, pin: "1234" }),
        });
      })(),
    );
    await at(60_000);

    expect(pinSignIn.value?.access_token).toBe(accessFor("D1"));
    expect(server.state.jar).toBe("D1");
    // Ravi's tablet session ended on the server, not only on the tablet.
    expect(ended.value).toBe("definitive");
    expect(server.state.revokedFamilies.has("C")).toBe(true);
    expect(server.state.alarms).toBe(0);
  });
});

describe("deadlines", () => {
  it("counts the caller's 10 s from the lock grant: a refresh queued behind a 25 s sign-in is not given up at 11 s", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    server.loginPlan.push({ kind: "after", ms: 25_000 });
    server.refreshPlan.push({ kind: "lost" }, { kind: "lost" });
    api.setAccessToken(STALE, WORKER);

    const signIn = track(
      api.apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: "manager@farm.test", password: "x" }),
      }),
    );
    await at(1_000);
    const refresh = track(api.refreshSessionDetailed());
    await at(24_999);
    expect(refresh.settled).toBe(false);
    expect(server.paths()).toEqual(["/api/auth/login"]);
    await at(25_000);
    expect(signIn.settled).toBe(true);
    expect(server.presented()).toEqual(["D1"]);
    await at(34_999);
    expect(refresh.settled).toBe(false);
    await at(35_000);
    expect(refresh.value).toEqual({ kind: "unavailable" });
  });

  it("gives every joiner its own 10 s: an early joiner gives up, a later one hears the re-present's answer", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "lost" }, { kind: "after", ms: 9_000 });

    const first = track(api.refreshSessionDetailed());
    await at(15_000);
    const early = track(api.refreshSessionDetailed());
    await at(21_000);
    const late = track(api.refreshSessionDetailed());
    await at(24_999);
    expect(early.settled).toBe(false);
    await at(25_000);
    expect(early.value).toEqual({ kind: "unavailable" });
    expect(late.settled).toBe(false);
    await at(29_000);
    expect(first.value).toEqual({ kind: "unavailable" });
    expect(late.value).toEqual(SESSION_C2);
    expect(server.presented()).toEqual(["C1", "C1"]);
    expect(server.sentAt("/api/auth/refresh")).toEqual([0, 20_000]);
  });
});

describe("what is re-presented: only a request that was never answered", () => {
  it.each([
    [408, "application/json"],
    [429, "application/json"],
    [500, "application/json"],
    [502, "text/html"],
    [503, "application/json"],
    [504, "text/html"],
    // A captive portal's or a proxy's page.
    [401, "text/html; charset=utf-8"],
    [200, "text/html"],
  ])("a %i (%s) is an answer: one request, 'unavailable', nobody signed out", async (status, contentType) => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const failure = vi.fn();
    api.setOnAuthFailure(failure);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "canned", status, contentType, body: "<html>busy</html>" });

    const outcome = track(api.refreshSessionDetailed());
    await at(0);
    expect(outcome.value).toEqual({ kind: "unavailable" });
    await at(40_000);
    expect(server.presented()).toEqual(["C1"]);
    expect(failure).not.toHaveBeenCalled();
  });

  it("the server's own 401 is its refusal: one request, 'rejected'", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({
      kind: "canned",
      status: 401,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Invalid or expired refresh token" }),
    });

    await expect(api.refreshSessionDetailed()).resolves.toEqual({ kind: "rejected" });
    await at(40_000);
    expect(server.presented()).toEqual(["C1"]);
  });

  it("a 200 whose body stalls after its headers is not re-presented: the rotated cookie came with the headers", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "stall-body" });

    const outcome = track(api.refreshSessionDetailed());
    await at(1_000);
    const signIn = track(
      api.apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: "manager@farm.test", password: "x" }),
      }),
    );
    await at(10_000);
    expect(outcome.value).toEqual({ kind: "unavailable" });
    await at(19_999);
    // The cap still bounds the body: the queued sign-in waits until 20 s.
    expect(server.paths()).toEqual(["/api/auth/refresh"]);
    await at(20_000);
    expect(server.paths()).toEqual(["/api/auth/refresh", "/api/auth/login"]);
    expect(server.presented()).toEqual(["C1"]);
    expect(signIn.settled).toBe(true);
    expect(server.state.alarms).toBe(0);
  });

  it("lets no queued cookie write slip in between a lost request and its re-present", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "lost" }, { kind: "after", ms: 2_000 });

    track(api.refreshSessionDetailed());
    await at(5_000);
    const signIn = track(
      api.apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: "manager@farm.test", password: "x" }),
      }),
    );
    await at(22_000);
    expect(server.paths()).toEqual(["/api/auth/refresh", "/api/auth/refresh", "/api/auth/login"]);
    expect(server.sentAt("/api/auth/login")).toEqual([22_000]);
    expect(server.presented()).toEqual(["C1", "C1"]);
    expect(signIn.settled).toBe(true);
    expect(server.state.jar).toBe("D1");
    expect(server.state.alarms).toBe(0);
  });
});

describe("a late answer", () => {
  it("is not installed into a newer session of the same worker", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "after", ms: 15_000 });

    track(api.refreshSessionDetailed());
    await at(12_000);
    api.setAccessToken(null);
    const newer = accessFor("N1");
    api.setAccessToken(newer, WORKER);
    await at(15_000);

    const read = track(api.apiFetch("/api/tasks"));
    await at(15_001);
    expect(read.settled).toBe(true);
    expect(server.state.sent.find((entry) => entry.path === "/api/tasks")?.authorization).toBe(
      `Bearer ${newer}`,
    );
  });

  it("lands its cookie before a sign-in queued behind it, and the new session refreshes with the sign-in's cookie", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push({ kind: "after", ms: 15_000 });

    track(api.refreshSessionDetailed());
    await at(12_000);
    api.setAccessToken(null);
    const signIn = track(
      api.apiFetch<{ access_token: string }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: "worker7@farm.test", password: "x" }),
      }),
    );
    await at(15_000);
    expect(server.paths()).toEqual(["/api/auth/refresh", "/api/auth/login"]);
    expect(server.sentAt("/api/auth/login")).toEqual([15_000]);
    expect(signIn.value?.access_token).toBe(accessFor("D1"));
    api.setAccessToken(accessFor("D1"), WORKER);

    await at(16_000);
    await expect(api.refreshSessionDetailed()).resolves.toEqual({
      kind: "session",
      body: sessionBody("D2"),
    });
    expect(server.presented()).toEqual(["C1", "D1"]);
    expect(server.state.alarms).toBe(0);
  });

  it.each([
    ["a late answer", [{ kind: "after", ms: 15_000 }] as Delivery[], 15_000],
    ["a re-present's answer", [{ kind: "lost" }, { kind: "after", ms: 5_000 }] as Delivery[], 25_000],
    ["a re-present that is lost too", [{ kind: "lost" }, { kind: "lost" }] as Delivery[], 30_000],
  ])("leaves no timer running once %s settled the flight", async (_label, plan, settledAt) => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    api.setAccessToken(STALE, WORKER);
    server.refreshPlan.push(...plan);

    const outcome = track(api.refreshSessionDetailed());
    await at(settledAt);
    await vi.advanceTimersByTimeAsync(1);
    expect(outcome.value).toEqual({ kind: "unavailable" } satisfies RefreshOutcome);
    expect(vi.getTimerCount()).toBe(0);
  });
});
