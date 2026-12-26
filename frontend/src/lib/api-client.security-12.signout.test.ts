/**
 * security-12 repair: a sign-out queued behind any holder of the auth-cookie
 * lock still reaches the server, with its own 15 s.
 *
 * The defect: logoutCurrentSession built its 15 s budget at the tap, before
 * rawFetch queued on the auth-cookie lock. security-12 lets a slow refresh
 * hold that lock for 20 s (30 s with its re-present), so a sign-out made in
 * the first seconds of a slow renewal spent its whole budget queuing and was
 * never sent: the server kept the session, the online tablet said the
 * sign-out would finish "when the tablet is back online", and at a shift
 * handover the next PIN sign-in then cleared the owed revocation. Every
 * request lifetime now starts once the lock is granted (requestLifetimeMs, in
 * rawFetch's execute).
 *
 * The harness is this file's own:
 * - farmApi(): the API and the browser's cookie jar. Every route has a
 *   delivery plan: prompt, after N ms, lost (the server committed and its
 *   answer never came), reset (the connection failed at once; the server
 *   never saw it) or status (an answer such as 503; the server did nothing).
 *   A refresh rotates a one-time cookie (a consumed one gets its unused
 *   successor back inside the grace; anything else revokes the family and
 *   raises the stolen-session alarm). A logout revokes the presented cookie's
 *   whole family when the server hears it and empties the jar when its answer
 *   lands. The sign-in routes mint family D, change-password family Q. Like a
 *   browser, an aborted request's late answer is dropped (Set-Cookie
 *   included), and a request whose signal is already aborted never leaves.
 * - oneWebLockForTheOrigin(): a FIFO Web Lock shared by every tab that honours
 *   each waiter's abort signal like the real one, so the 62 s lock wait is
 *   real here.
 * - openTab(): a fresh instance of the API client and of the pending sign-out
 *   marker per tab (each tab has its own memory marker and attempt counter);
 *   localStorage is shared, as in a browser.
 * - endShift(tab): AuthProvider.signOut's durable revocation by hand.
 * - pinPad(tab): the PIN pad's submit (settle the pending sign-out, then
 *   worker-login).
 * AbortSignal.timeout runs on the faked clock, so every request budget is
 * real too. The rows assert the exact send and abort moments, the cookie
 * presented and the bearer sent, and, wherever the server heard a sign-out,
 * the family it revoked.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** 17 Dec 2026, 11:30 IST: every timeline below starts here. */
const START = new Date("2026-12-17T06:00:00.000Z");
const WORKER = 7;
const LOCK_NAME = "goatfarm-auth-refresh";
const BUSY = "Another authentication change is still finishing. Try again shortly.";

function elapsed(): number {
  return Date.now() - START.getTime();
}

/** An unsigned JWT: the client reads only the unverified `sub` claim. */
function jwt(claims: Record<string, unknown>): string {
  const payload = globalThis
    .btoa(JSON.stringify(claims))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
  return `header.${payload}.signature`;
}

function claimsOf(token: string): Record<string, unknown> {
  const payload = token.split(".")[1] ?? "";
  const padded = payload
    .replace(/-/g, "+")
    .replace(/_/g, "/")
    .padEnd(Math.ceil(payload.length / 4) * 4, "=");
  return JSON.parse(globalThis.atob(padded)) as Record<string, unknown>;
}

/** The access token the server mints along with refresh cookie `cookie`. */
function accessFor(cookie: string): string {
  return jwt({ sub: String(WORKER), cookie });
}

/** The access token a tab has installed: minted before the rotation and,
 *  after 30 idle minutes, expired. It is the bearer End shift sends. */
function bearerOfTab(tab: string): string {
  return jwt({ sub: String(WORKER), tab });
}

/** Whose bearer rode along: the tab's name, or the cookie it was minted with. */
function who(authorization: string | null): string | null {
  if (authorization === null) return null;
  const claims = claimsOf(authorization.replace(/^Bearer /, ""));
  const name = claims.tab ?? claims.cookie;
  return typeof name === "string" ? name : "?";
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function tokenOut(cookie: string) {
  return {
    access_token: accessFor(cookie),
    token_type: "bearer",
    user: { id: WORKER, email: "ravi@farm.test", name: "Ravi" },
  };
}

type Delivery =
  | { kind: "prompt" }
  | { kind: "after"; ms: number }
  /** The server committed; its answer never comes back. */
  | { kind: "lost" }
  /** The connection fails at once (TypeError): the server never saw it. */
  | { kind: "reset" }
  /** The server answered this status and did nothing (a 503 while it restarts). */
  | { kind: "status"; status: number };

const PROMPT: Delivery = { kind: "prompt" };
const LOST: Delivery = { kind: "lost" };
const after = (ms: number): Delivery => ({ kind: "after", ms });

interface Sent {
  /** The path without /api/auth/, its query or a trailing slash. */
  route: string;
  /** Milliseconds since START. */
  at: number;
  /** The refresh cookie the jar presented with it. */
  cookie: string | null;
  bearer: string | null;
  /** When its signal cut it off while it was still unanswered. */
  abortedAt: number | null;
}

/** [route, sent at, bearer, cookie presented]. */
type Row = [string, number, string | null, string | null];

const SIGN_IN_ROUTES = new Set(["login", "worker-login", "totp/challenge", "register"]);

function routeOf(path: string): string {
  return path
    .split(/[?#]/, 1)[0]
    .replace(/\/$/, "")
    .replace(/^\/api\/auth\//, "");
}

/** The API and the browser's cookie jar (see the file comment). */
function farmApi({ graceMs = 30_000 }: { graceMs?: number } = {}) {
  const state = {
    jar: "C1" as string | null,
    sent: [] as Sent[],
    /** Every fetch call, including those whose signal had already aborted. */
    calls: [] as Array<{ route: string; at: number; live: boolean }>,
    /** auth.refresh.family_revoked events (the stolen-session alarm). */
    alarms: 0,
    revoked: new Set<string>(),
  };
  const familyOf = new Map<string, string>([["C1", "C"]]);
  const serials = new Map<string, number>([["C", 1]]);
  const consumedAt = new Map<string, number>();
  const successorOf = new Map<string, string>();
  const plans = {
    refresh: [] as Delivery[],
    logout: [] as Delivery[],
    /** login, worker-login, totp/challenge and register: they mint family D. */
    signIn: [] as Delivery[],
    /** change-password: it mints family Q. */
    changePassword: [] as Delivery[],
    deleteAccount: [] as Delivery[],
  };

  function mint(family: string): string {
    const serial = (serials.get(family) ?? 0) + 1;
    serials.set(family, serial);
    const cookie = `${family}${serial}`;
    familyOf.set(cookie, family);
    return cookie;
  }

  /** POST /api/auth/refresh on the server, committed when it is heard. */
  function rotate(cookie: string | null): string | null {
    if (cookie === null) return null;
    const family = familyOf.get(cookie);
    if (family === undefined || state.revoked.has(family)) return null;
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
    state.revoked.add(family);
    state.alarms += 1;
    return null;
  }

  function heard(delivery: Delivery): boolean {
    return delivery.kind !== "reset" && delivery.kind !== "status";
  }

  /** Deliver `land()` (which applies the answer's Set-Cookie) as planned,
   *  unless the request is aborted first. */
  function deliver(
    entry: Sent,
    signal: AbortSignal | null,
    delivery: Delivery,
    land: () => Response,
  ): Promise<Response> {
    return new Promise<Response>((resolve, reject) => {
      let done = false;
      const arrive = () => {
        if (done) return;
        done = true;
        resolve(land());
      };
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
        case "status":
          done = true;
          resolve(json(delivery.status, { detail: "The service is restarting." }));
          break;
        default:
          arrive();
      }
    });
  }

  const fetchStub = vi.fn((input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const route = routeOf(String(input));
    const method = (init?.method ?? "GET").toUpperCase();
    const signal = init?.signal ?? null;
    state.calls.push({ route, at: elapsed(), live: !signal?.aborted });
    // A request whose signal is already aborted never leaves the browser.
    if (signal?.aborted) {
      return Promise.reject(
        signal.reason ?? new DOMException("The operation was aborted.", "AbortError"),
      );
    }
    const cookie = init?.credentials === "omit" ? null : state.jar;
    const entry: Sent = {
      route,
      at: elapsed(),
      cookie,
      bearer: who(new Headers(init?.headers).get("Authorization")),
      abortedAt: null,
    };
    state.sent.push(entry);
    if (route === "refresh") {
      const delivery = plans.refresh.shift() ?? PROMPT;
      const next = heard(delivery) ? rotate(cookie) : null;
      return deliver(entry, signal, delivery, () => {
        if (next === null) return json(401, { detail: "Invalid or expired refresh token" });
        state.jar = next;
        return json(200, tokenOut(next));
      });
    }
    if (route === "logout") {
      const delivery = plans.logout.shift() ?? PROMPT;
      if (heard(delivery)) {
        // Logout is a family boundary: the presented cookie's whole family.
        const family = cookie === null ? undefined : familyOf.get(cookie);
        if (family !== undefined) state.revoked.add(family);
      }
      return deliver(entry, signal, delivery, () => {
        state.jar = null;
        return new Response(null, { status: 204 });
      });
    }
    if (SIGN_IN_ROUTES.has(route) || route === "change-password") {
      const signIn = SIGN_IN_ROUTES.has(route);
      const delivery = (signIn ? plans.signIn : plans.changePassword).shift() ?? PROMPT;
      const next = heard(delivery) ? mint(signIn ? "D" : "Q") : "";
      return deliver(entry, signal, delivery, () => {
        state.jar = next;
        return json(200, tokenOut(next));
      });
    }
    if (route === "account" && method === "DELETE") {
      const delivery = plans.deleteAccount.shift() ?? PROMPT;
      return deliver(entry, signal, delivery, () => {
        state.jar = null;
        return new Response(null, { status: 204 });
      });
    }
    // Any other read: the tabs' expired bearers are refused.
    return Promise.resolve(json(401, { detail: "Could not validate credentials" }));
  });

  return {
    fetch: fetchStub,
    state,
    plans,
    rows: (): Row[] =>
      state.sent.map((entry): Row => [entry.route, entry.at, entry.bearer, entry.cookie]),
    /** The send-log entries of one route, in order. */
    of: (route: string): Sent[] => state.sent.filter((entry) => entry.route === route),
  };
}

/** One origin-wide Web Lock shared by every tab: FIFO, a queued callback
 *  starts only once the previous holder settled, and a waiter whose signal
 *  aborts before its turn is rejected and its callback never runs (the real
 *  Web Lock's behaviour, which makes the 62 s lock wait observable). */
function oneWebLockForTheOrigin() {
  let tail: Promise<unknown> = Promise.resolve();
  const request = vi.fn(
    (_name: string, options: LockOptions, callback: () => Promise<unknown>): Promise<unknown> => {
      let granted = false;
      let refuse: (reason: unknown) => void = () => undefined;
      const refused = new Promise<never>((_resolve, reject) => {
        refuse = reject;
      });
      options.signal?.addEventListener(
        "abort",
        () => {
          if (!granted) refuse(new DOMException("The lock request was aborted.", "AbortError"));
        },
        { once: true },
      );
      const turn = tail.then(() => {
        if (options.signal?.aborted) {
          throw new DOMException("The lock request was aborted.", "AbortError");
        }
        granted = true;
        return callback();
      });
      tail = turn.then(
        () => undefined,
        () => undefined,
      );
      return Promise.race([turn, refused]);
    },
  );
  vi.stubGlobal("navigator", { locks: { request } });
  return request;
}

/** Route AbortSignal.timeout through the faked setTimeout (it is not fake-
 *  timer driven), so every request budget runs on the test's clock. */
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
  /** When it settled, in milliseconds since START. */
  at: number | null;
}

function track<T>(promise: Promise<T>): Box<T> {
  const box: Box<T> = { settled: false, value: undefined, error: undefined, at: null };
  promise.then(
    (value) => {
      box.settled = true;
      box.value = value;
      box.at = elapsed();
    },
    (error: unknown) => {
      box.settled = true;
      box.error = error;
      box.at = elapsed();
    },
  );
  return box;
}

/** Move the faked clock to `ms` after START. */
async function at(ms: number): Promise<void> {
  const now = elapsed();
  if (ms < now) throw new Error(`the timeline went backwards: ${ms} < ${now}`);
  await vi.advanceTimersByTimeAsync(ms - now);
}

/** A tab of the same browser: its own instance of the API client and of the
 *  pending sign-out marker; localStorage is shared. */
async function openTab() {
  vi.resetModules();
  const api = await import("@/lib/api-client");
  const marker = await import("@/lib/pending-revocation");
  return { api, marker };
}

type Tab = Awaited<ReturnType<typeof openTab>>;
type LogoutOutcome = Awaited<ReturnType<Tab["api"]["logoutCurrentSession"]>>;

/** End shift, as AuthProvider.signOut does it (revokeDurably, then the local
 *  teardown): the durable marker, an attempt on the wire, the logout fired
 *  while the bearer is still installed, then the bearer dropped. */
function endShift(tab: Tab, userId: number | null = WORKER): Box<LogoutOutcome> {
  const marker = tab.marker.writePendingRevocation(userId);
  const endAttempt = tab.marker.beginPendingRevocationAttempt();
  const outcome = tab.api.logoutCurrentSession();
  tab.api.setAccessToken(null);
  return track(
    outcome
      .then(async (answer) => {
        if (answer === "definitive") tab.marker.clearPendingRevocation(marker);
        else if (answer === "cookie-mismatch") await tab.api.revokeRefreshCookieOnly();
        return answer;
      })
      .finally(endAttempt),
  );
}

/** The PIN pad's submit: settle the pending sign-out, then worker-login. */
function pinPad(tab: Tab) {
  const settle = tab.api.settlePendingRevocation();
  const signIn = settle.then(() =>
    tab.api.apiFetch<{ access_token: string }>("/api/auth/worker-login", {
      method: "POST",
      body: JSON.stringify({ farm_id: 1, membership_id: 2, pin: "1234" }),
    }),
  );
  return { settle: track(settle), signIn: track(signIn) };
}

/** Site data blocked: localStorage throws, so a tab's marker lives only in
 *  that tab's memory. Returns the restore. */
function blockStorage(): () => void {
  const own = Object.getOwnPropertyDescriptor(window, "localStorage");
  Object.defineProperty(window, "localStorage", {
    configurable: true,
    get() {
      throw new DOMException("Site data is blocked.", "SecurityError");
    },
  });
  return () => {
    if (own) Object.defineProperty(window, "localStorage", own);
    else Reflect.deleteProperty(window, "localStorage");
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(START);
  // No Web Locks unless a test stubs them: the realm-local lock orders a tab.
  vi.stubGlobal("navigator", undefined);
  fakeTimeoutSignals();
});

afterEach(async () => {
  // Every request reaches its budget and every lock wait its end.
  await vi.advanceTimersByTimeAsync(240_000);
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("End shift during this tab's slow refresh", () => {
  // T06
  it.each([
    ["answered at 18 s", after(18_000), 18_000, "C2"],
    ["whose answer is lost", LOST, 20_000, "C1"],
  ])(
    "End shift 1 s into a refresh %s is sent when the refresh lets the lock go, with 15 s of its own",
    async (_label, delivery, sentAt, cookie) => {
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      const tab = await openTab();
      tab.api.setAccessToken(bearerOfTab("A"), WORKER);
      server.plans.refresh.push(delivery);
      server.plans.logout.push(LOST);

      track(tab.api.refreshSessionDetailed());
      await at(1_000);
      const shift = endShift(tab);
      await at(sentAt - 1);
      expect(server.rows()).toEqual([["refresh", 0, null, "C1"]]);
      await at(sentAt);
      // The click-time bearer, and whatever cookie the jar holds now: the
      // rotated one if it landed, the consumed one if not.
      expect(server.rows()).toEqual([
        ["refresh", 0, null, "C1"],
        ["logout", sentAt, "A", cookie],
      ]);
      await at(sentAt + 14_999);
      expect(server.of("logout")[0].abortedAt).toBeNull();
      expect(shift.settled).toBe(false);
      await at(sentAt + 15_000);
      expect(server.of("logout")[0].abortedAt).toBe(sentAt + 15_000);
      expect(shift.value).toBe("transient");
      expect(shift.at).toBe(sentAt + 15_000);
      // The server heard it even though its answer was lost.
      expect([...server.state.revoked]).toEqual(["C"]);
      await at(120_000);
      // Exactly one logout, and no re-present of the lost refresh.
      expect(server.rows()).toHaveLength(2);
      expect(server.state.alarms).toBe(0);
    },
  );

  // T14
  it.each([[4_999], [5_001]])(
    "End shift %i ms into a refresh whose answer is lost is answered once the refresh lets go at 20 s",
    async (endShiftAt) => {
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      const tab = await openTab();
      tab.api.setAccessToken(bearerOfTab("A"), WORKER);
      server.plans.refresh.push(LOST);

      track(tab.api.refreshSessionDetailed());
      await at(endShiftAt);
      const shift = endShift(tab);
      await at(20_000);
      expect(server.rows()).toEqual([
        ["refresh", 0, null, "C1"],
        ["logout", 20_000, "A", "C1"],
      ]);
      expect(shift.value).toBe("definitive");
      expect([...server.state.revoked]).toEqual(["C"]);
      expect(tab.marker.readPendingRevocation()).toBeNull();
      expect(server.state.alarms).toBe(0);
    },
  );

  // T17
  it("End shift during the re-present is sent when the re-present's answer lands, and the late token is not installed", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setCurrentFarmId("1");
    tab.api.setAccessToken(bearerOfTab("A"), WORKER);
    server.plans.refresh.push(LOST, after(5_000));

    track(tab.api.refreshSessionDetailed());
    await at(22_000);
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["refresh", 20_000, null, "C1"],
    ]);
    const shift = endShift(tab);
    expect(tab.api.currentRequestScope()).toBeNull();
    await at(24_999);
    expect(server.of("logout")).toEqual([]);
    await at(25_000);
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["refresh", 20_000, null, "C1"],
      ["logout", 25_000, "A", "C2"],
    ]);
    expect(shift.value).toBe("definitive");
    // The signed-out tab got no token back from the late answer.
    expect(tab.api.currentRequestScope()).toBeNull();
    expect([...server.state.revoked]).toEqual(["C"]);
    expect(server.state.alarms).toBe(0);
  });

  // T16
  it("an offline End shift: the logout's fetch is made at 20 s with a live signal, fails, and the sign-out stays owed", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(bearerOfTab("A"), WORKER);
    server.plans.refresh.push(LOST);
    server.plans.logout.push({ kind: "reset" });

    track(tab.api.refreshSessionDetailed());
    await at(1_000);
    const shift = endShift(tab);
    await at(19_999);
    // Queued behind the refresh: the attempt is still on its way.
    expect(tab.marker.pendingRevocationNoticeVisible()).toBe(false);
    await at(20_000);
    expect(server.state.calls.filter((call) => call.route === "logout")).toEqual([
      { route: "logout", at: 20_000, live: true },
    ]);
    expect(shift.value).toBe("transient");
    expect(shift.at).toBe(20_000);
    expect(tab.marker.readPendingRevocation()).not.toBeNull();
    expect(tab.marker.pendingRevocationNoticeVisible()).toBe(true);
    expect(server.state.revoked.size).toBe(0);

    // Back online: the cookie-only revocation finishes it.
    await at(21_000);
    const retry = track(tab.api.revokeRefreshCookieOnly());
    await at(21_000);
    expect(retry.value).toBe("definitive");
    expect(server.rows().at(-1)).toEqual(["logout", 21_000, null, "C1"]);
    expect(tab.marker.readPendingRevocation()).toBeNull();
    expect(tab.marker.pendingRevocationNoticeVisible()).toBe(false);
    expect([...server.state.revoked]).toEqual(["C"]);
  });

  // T18
  it("a logout with no holder is sent at once and given up at exactly 15 s", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(bearerOfTab("A"), WORKER);
    server.plans.logout.push(LOST);

    const shift = endShift(tab);
    await at(0);
    expect(server.rows()).toEqual([["logout", 0, "A", "C1"]]);
    await at(14_999);
    expect(shift.settled).toBe(false);
    await at(15_000);
    expect(server.of("logout")[0].abortedAt).toBe(15_000);
    expect(shift.value).toBe("transient");
    expect(tab.marker.readPendingRevocation()).not.toBeNull();
  });
});

describe("request lifetimes start at the lock grant", () => {
  const HOLDERS: Array<[string, Delivery[], number, string]> = [
    ["a refresh answered at 18 s", [after(18_000)], 18_000, "C2"],
    ["a refresh lost twice (re-presented at 20 s)", [LOST, LOST], 30_000, "C1"],
  ];

  // T07
  it.each(HOLDERS)(
    "POST /api/auth/logout through apiFetch, queued 1 s into %s, is aborted 15 s after it is sent",
    async (_label, plan, grant, cookie) => {
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      const tab = await openTab();
      tab.api.setAccessToken(bearerOfTab("A"), WORKER);
      server.plans.refresh.push(...plan);
      server.plans.logout.push(LOST);

      track(tab.api.refreshSessionDetailed());
      await at(1_000);
      const logout = track(tab.api.apiFetch("/api/auth/logout", { method: "POST" }));
      await at(grant);
      expect(server.rows().at(-1)).toEqual(["logout", grant, "A", cookie]);
      await at(grant + 14_999);
      expect(server.of("logout")[0].abortedAt).toBeNull();
      await at(grant + 15_000);
      expect(server.of("logout")[0].abortedAt).toBe(grant + 15_000);
      expect(logout.at).toBe(grant + 15_000);
      expect((logout.error as DOMException).name).toBe("TimeoutError");
    },
  );

  type PlanName = keyof ReturnType<typeof farmApi>["plans"];
  const COOKIE_WRITES: Array<[string, string, string, PlanName]> = [
    ["POST", "/api/auth/login", "login", "signIn"],
    ["POST", "/api/auth/worker-login", "worker-login", "signIn"],
    ["POST", "/api/auth/totp/challenge", "totp/challenge", "signIn"],
    ["POST", "/api/auth/register", "register", "signIn"],
    ["POST", "/api/auth/change-password", "change-password", "changePassword"],
    ["DELETE", "/api/auth/account", "account", "deleteAccount"],
  ];
  type WriteCase = [string, string, Delivery[], number, string, string, string, string, PlanName];
  const WRITE_CASES: WriteCase[] = HOLDERS.flatMap(([holder, plan, grant, cookie]) =>
    COOKIE_WRITES.map(([method, path, route, planName]): WriteCase => [
      `${method} ${path}`,
      holder,
      plan,
      grant,
      cookie,
      method,
      path,
      route,
      planName,
    ]),
  );

  // T08
  it.each(WRITE_CASES)(
    "%s queued 1 s into %s is sent at the grant and keeps 60 s from it",
    async (_label, _holder, plan, grant, cookie, method, path, route, planName) => {
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      const tab = await openTab();
      tab.api.setAccessToken(bearerOfTab("A"), WORKER);
      server.plans.refresh.push(...plan);
      server.plans[planName].push(LOST);

      track(tab.api.refreshSessionDetailed());
      await at(1_000);
      const write = track(
        tab.api.apiFetch(path, { method, body: JSON.stringify({ password: "x" }) }),
      );
      await at(grant - 1);
      expect(server.of(route)).toEqual([]);
      await at(grant);
      expect(server.rows().at(-1)).toEqual([route, grant, "A", cookie]);
      await at(grant + 59_999);
      expect(server.of(route)[0].abortedAt).toBeNull();
      expect(write.settled).toBe(false);
      await at(grant + 60_000);
      expect(server.of(route)[0].abortedAt).toBe(grant + 60_000);
      expect((write.error as DOMException).name).toBe("TimeoutError");
    },
  );

  // T20
  it("a logout whose lock is never granted is 'transient' at exactly 62 s and sends nothing", async () => {
    const request = oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(bearerOfTab("A"), WORKER);
    // Another tab holds the cookie lock and never lets it go.
    void request(LOCK_NAME, {}, () => new Promise<never>(() => undefined));

    const shift = endShift(tab);
    await at(61_999);
    expect(shift.settled).toBe(false);
    await at(62_000);
    expect(shift.value).toBe("transient");
    expect(server.state.calls).toEqual([]);
    expect(tab.marker.readPendingRevocation()).not.toBeNull();
  });
});

describe("End shift in another tab of the same browser", () => {
  // T09
  it.each([
    ["answered at 18 s", after(18_000), 18_000, "C2"],
    ["whose answer is lost", LOST, 20_000, "C1"],
  ])(
    "tab B's End shift 1 s into tab A's refresh %s is sent and answered when tab A lets go",
    async (_label, delivery, sentAt, cookie) => {
      oneWebLockForTheOrigin();
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      const tabA = await openTab();
      const tabB = await openTab();
      tabA.api.setAccessToken(bearerOfTab("A"), WORKER);
      tabB.api.setAccessToken(bearerOfTab("B"), WORKER);
      server.plans.refresh.push(delivery);

      track(tabA.api.refreshSessionDetailed());
      await at(1_000);
      const shift = endShift(tabB);
      await at(sentAt - 1);
      expect(server.rows()).toEqual([["refresh", 0, null, "C1"]]);
      await at(sentAt);
      expect(server.rows()).toEqual([
        ["refresh", 0, null, "C1"],
        ["logout", sentAt, "B", cookie],
      ]);
      expect(shift.value).toBe("definitive");
      expect([...server.state.revoked]).toEqual(["C"]);
      expect(tabB.marker.readPendingRevocation()).toBeNull();
      await at(120_000);
      // Tab A saw the marker: no re-present of a lost answer.
      expect(server.rows()).toHaveLength(2);
      expect(server.state.alarms).toBe(0);
    },
  );

  // T10
  it("with site data blocked, tab A re-presents and holds the lock to 30 s; tab B's End shift is sent then", async () => {
    oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    const restore = blockStorage();
    try {
      tabA.api.setAccessToken(bearerOfTab("A"), WORKER);
      tabB.api.setAccessToken(bearerOfTab("B"), WORKER);
      server.plans.refresh.push(LOST, LOST);

      track(tabA.api.refreshSessionDetailed());
      await at(1_000);
      const shift = endShift(tabB);
      // Tab B's marker lives only in tab B's memory.
      expect(tabA.marker.readPendingRevocation()).toBeNull();
      await at(29_999);
      expect(server.rows()).toEqual([
        ["refresh", 0, null, "C1"],
        ["refresh", 20_000, null, "C1"],
      ]);
      await at(30_000);
      expect(server.rows().at(-1)).toEqual(["logout", 30_000, "B", "C1"]);
      expect(shift.value).toBe("definitive");
      expect([...server.state.revoked]).toEqual(["C"]);
      expect(tabB.marker.readPendingRevocation()).toBeNull();
      expect(server.state.alarms).toBe(0);
    } finally {
      restore();
    }
  });

  // T19
  it("another tab's cookie-only revocation queued behind this tab's lost refresh is sent at 20 s without a bearer", async () => {
    oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    tabA.api.setAccessToken(bearerOfTab("A"), WORKER);
    server.plans.refresh.push(LOST);

    track(tabA.api.refreshSessionDetailed());
    await at(1_000);
    // Tab B owes an earlier sign-out and tries again (its 'online' retry).
    tabB.marker.writePendingRevocation(WORKER);
    const retry = track(tabB.api.revokeRefreshCookieOnly());
    await at(19_999);
    expect(server.of("logout")).toEqual([]);
    await at(20_000);
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["logout", 20_000, null, "C1"],
    ]);
    expect(retry.value).toBe("definitive");
    expect(tabB.marker.readPendingRevocation()).toBeNull();
    expect([...server.state.revoked]).toEqual(["C"]);
  });

  // T15
  it("a sign-out queued behind another tab's slow sign-in is sent when it lands and ends that new session (the cookie in the jar)", async () => {
    oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    tabB.api.setAccessToken(bearerOfTab("B"), WORKER);
    server.plans.signIn.push(after(40_000));

    const signIn = track(
      tabA.api.apiFetch<{ access_token: string }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: "manager@farm.test", password: "x" }),
      }),
    );
    await at(1_000);
    const shift = endShift(tabB);
    await at(39_999);
    expect(server.rows()).toEqual([["login", 0, null, "C1"]]);
    await at(40_000);
    expect(signIn.value?.access_token).toBe(accessFor("D1"));
    // The jar held the sign-in's D1 by then: security-07's "a sign-out signs
    // the whole browser out". C1 was overwritten and lapses at its cap.
    expect(server.rows()).toEqual([
      ["login", 0, null, "C1"],
      ["logout", 40_000, "B", "D1"],
    ]);
    expect(shift.value).toBe("definitive");
    expect([...server.state.revoked]).toEqual(["D"]);
    expect(tabB.marker.readPendingRevocation()).toBeNull();
    await at(120_000);
    expect(server.rows()).toHaveLength(2);
  });

  // T37
  it.each([
    ["answered at 18 s", after(18_000), 18_000],
    ["whose answer is lost", LOST, 20_000],
  ])(
    "the back-online notice: never in the tab whose sign-out is queued; in the other tab only until the answer lands (refresh %s)",
    async (_label, delivery, answeredAt) => {
      oneWebLockForTheOrigin();
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      const tabA = await openTab();
      const tabB = await openTab();
      tabA.api.setAccessToken(bearerOfTab("A"), WORKER);
      tabB.api.setAccessToken(bearerOfTab("B"), WORKER);
      server.plans.refresh.push(delivery);

      track(tabA.api.refreshSessionDetailed());
      await at(1_000);
      const shift = endShift(tabB);
      const notice = (): [boolean, boolean] => [
        tabA.marker.pendingRevocationNoticeVisible(),
        tabB.marker.pendingRevocationNoticeVisible(),
      ];
      // Tab A shares the marker but not tab B's attempt counter (per tab).
      for (const checkpoint of [1_001, 10_000, answeredAt - 1]) {
        await at(checkpoint);
        expect(notice()).toEqual([true, false]);
      }
      for (const checkpoint of [answeredAt, answeredAt + 100, 40_000]) {
        await at(checkpoint);
        expect(notice()).toEqual([false, false]);
      }
      expect(shift.value).toBe("definitive");
      expect(server.rows().at(-1)?.[0]).toBe("logout");
    },
  );
});

describe("the next worker's PIN sign-in after End shift", () => {
  // T11
  it("same tab, the old worker's logout lost: it is sent at 20 s and given up at 35 s, then the PIN sign-in goes", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(bearerOfTab("A"), WORKER);
    server.plans.refresh.push(LOST);
    server.plans.logout.push(LOST);

    track(tab.api.refreshSessionDetailed());
    await at(1_000);
    const shift = endShift(tab);
    await at(5_000);
    const pin = pinPad(tab);
    await at(5_000);
    // The refresh flight is a cookie write in flight: the settle stands aside.
    expect(pin.settle.value).toBe("superseded");
    await at(20_000);
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["logout", 20_000, "A", "C1"],
    ]);
    await at(34_999);
    expect(server.of("logout")[0].abortedAt).toBeNull();
    expect(server.of("worker-login")).toEqual([]);
    await at(35_000);
    expect(server.of("logout")[0].abortedAt).toBe(35_000);
    expect(shift.value).toBe("transient");
    expect(server.rows().at(-1)).toEqual(["worker-login", 35_000, null, "C1"]);
    expect(pin.signIn.value?.access_token).toBe(accessFor("D1"));
    expect(server.state.jar).toBe("D1");
    // The sign-in replaced the cookie, so it cleared the owed revocation
    // (security-07); the server had heard the lost logout anyway.
    expect(tab.marker.readPendingRevocation()).toBeNull();
    expect([...server.state.revoked]).toEqual(["C"]);
    expect(server.state.alarms).toBe(0);
  });

  // T12
  it("same tab, End shift during the re-present on a dead link: logout at 30 s, PIN sign-in at 45 s", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(bearerOfTab("A"), WORKER);
    server.plans.refresh.push(LOST, LOST);
    server.plans.logout.push(LOST);

    track(tab.api.refreshSessionDetailed());
    await at(25_000);
    const shift = endShift(tab);
    await at(26_000);
    const pin = pinPad(tab);
    await at(26_000);
    expect(pin.settle.value).toBe("superseded");
    await at(44_999);
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["refresh", 20_000, null, "C1"],
      ["logout", 30_000, "A", "C1"],
    ]);
    await at(45_000);
    expect(server.of("logout")[0].abortedAt).toBe(45_000);
    expect(shift.value).toBe("transient");
    expect(server.rows().at(-1)).toEqual(["worker-login", 45_000, null, "C1"]);
    expect(pin.signIn.value?.access_token).toBe(accessFor("D1"));
  });

  // T33
  it("same tab, PIN typed after the renewal ended, dead link: logout at 20 s, the PIN pad's retry at 35 s, sign-in at 50 s", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(bearerOfTab("A"), WORKER);
    server.plans.refresh.push(LOST);
    server.plans.logout.push(LOST, LOST);

    track(tab.api.refreshSessionDetailed());
    await at(1_000);
    const shift = endShift(tab);
    await at(21_000);
    // The logout is not a cookie write: the settle queues its own retry.
    const pin = pinPad(tab);
    await at(24_999);
    expect(pin.settle.settled).toBe(false);
    await at(25_000);
    expect(pin.settle.value).toBe("pending");
    await at(49_999);
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["logout", 20_000, "A", "C1"],
      ["logout", 35_000, null, "C1"],
    ]);
    expect(shift.value).toBe("transient");
    expect(shift.at).toBe(35_000);
    await at(50_000);
    expect(server.of("logout").map((entry) => entry.abortedAt)).toEqual([35_000, 50_000]);
    expect(server.rows().at(-1)).toEqual(["worker-login", 50_000, null, "C1"]);
    expect(pin.signIn.value?.access_token).toBe(accessFor("D1"));
    expect(tab.marker.readPendingRevocation()).toBeNull();
  });

  // T34
  it("two tabs, shared storage, dead link: logout at 20 s, the PIN pad's retry at 35 s, sign-in at 50 s", async () => {
    oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    tabA.api.setAccessToken(bearerOfTab("A"), WORKER);
    tabB.api.setAccessToken(bearerOfTab("B"), WORKER);
    server.plans.refresh.push(LOST, LOST);
    server.plans.logout.push(LOST, LOST);

    track(tabA.api.refreshSessionDetailed());
    await at(1_000);
    const shift = endShift(tabB);
    await at(5_000);
    const pin = pinPad(tabB);
    await at(9_000);
    expect(pin.settle.value).toBe("pending");
    await at(49_999);
    // Tab A saw the marker at 20 s: one refresh only.
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["logout", 20_000, "B", "C1"],
      ["logout", 35_000, null, "C1"],
    ]);
    expect(shift.at).toBe(35_000);
    await at(50_000);
    expect(server.rows().at(-1)).toEqual(["worker-login", 50_000, null, "C1"]);
    expect(pin.signIn.value?.access_token).toBe(accessFor("D1"));
  });

  // T13
  it("two tabs, site data blocked, dead link: the PIN sign-in waits for the re-present, the logout and the PIN pad's retry (sent at 60 s)", async () => {
    oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    const restore = blockStorage();
    try {
      tabA.api.setAccessToken(bearerOfTab("A"), WORKER);
      tabB.api.setAccessToken(bearerOfTab("B"), WORKER);
      server.plans.refresh.push(LOST, LOST);
      server.plans.logout.push(LOST, LOST);

      track(tabA.api.refreshSessionDetailed());
      await at(1_000);
      const shift = endShift(tabB);
      await at(5_000);
      const pin = pinPad(tabB);
      await at(8_999);
      expect(pin.settle.settled).toBe(false);
      await at(9_000);
      expect(pin.settle.value).toBe("pending");
      await at(59_999);
      expect(server.rows()).toEqual([
        ["refresh", 0, null, "C1"],
        ["refresh", 20_000, null, "C1"],
        ["logout", 30_000, "B", "C1"],
        ["logout", 45_000, null, "C1"],
      ]);
      expect(shift.value).toBe("transient");
      expect(shift.at).toBe(45_000);
      await at(60_000);
      expect(server.of("logout").map((entry) => entry.abortedAt)).toEqual([45_000, 60_000]);
      // 51 s into its 62 s lock wait.
      expect(server.rows().at(-1)).toEqual(["worker-login", 60_000, null, "C1"]);
      expect(pin.signIn.value?.access_token).toBe(accessFor("D1"));
      expect(tabB.marker.readPendingRevocation()).toBeNull();
    } finally {
      restore();
    }
  });

  // T35
  it("four tabs on a dead link: a PIN sign-in past its 62 s lock wait fails at exactly 70 s, unsent, and a later one goes at once", async () => {
    oneWebLockForTheOrigin();
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tabA = await openTab();
    const tabB = await openTab();
    const tabC = await openTab();
    const tabD = await openTab();
    tabA.api.setAccessToken(bearerOfTab("A"), WORKER);
    tabB.api.setAccessToken(bearerOfTab("B"), WORKER);
    server.plans.refresh.push(LOST, LOST);
    server.plans.logout.push(LOST, LOST, LOST, LOST);

    track(tabA.api.refreshSessionDetailed());
    await at(1_000);
    const shift = endShift(tabB);
    await at(1_500);
    // Tabs C and D see the shared marker and retry it ('online').
    const retryC = track(tabC.api.revokeRefreshCookieOnly());
    await at(2_000);
    const retryD = track(tabD.api.revokeRefreshCookieOnly());
    await at(4_000);
    const pin = pinPad(tabB);
    await at(8_000);
    expect(pin.settle.value).toBe("pending");
    await at(69_999);
    expect(pin.signIn.settled).toBe(false);
    expect(server.rows()).toEqual([
      ["refresh", 0, null, "C1"],
      ["logout", 20_000, "B", "C1"],
      ["logout", 35_000, null, "C1"],
      ["logout", 50_000, null, "C1"],
      ["logout", 65_000, null, "C1"],
    ]);
    expect([shift.at, retryC.at, retryD.at]).toEqual([35_000, 50_000, 65_000]);
    await at(70_000);
    // The tab's own instance of the API client's ApiError.
    expect(pin.signIn.error).toBeInstanceOf(tabB.api.ApiError);
    expect(pin.signIn.error).toMatchObject({ status: 429, detail: BUSY });
    await at(81_000);
    expect(server.of("worker-login")).toEqual([]);
    const again = track(
      tabB.api.apiFetch<{ access_token: string }>("/api/auth/worker-login", {
        method: "POST",
        body: JSON.stringify({ farm_id: 1, membership_id: 2, pin: "1234" }),
      }),
    );
    await at(81_000);
    expect(server.rows().at(-1)).toEqual(["worker-login", 81_000, null, "C1"]);
    expect(again.value?.access_token).toBe(accessFor("D1"));
  });
});

describe("a cookie write of the same account queued ahead of Sign out", () => {
  // T38
  it("a password change answered at 25 s: the sign-out is sent then with the click-time bearer and ends the new family Q", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(accessFor("C1"), WORKER);
    server.plans.changePassword.push(after(25_000));

    const change = track(
      tab.api.apiFetch("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({ current_password: "old", new_password: "new" }),
      }),
    );
    await at(1_000);
    const shift = endShift(tab);
    await at(24_999);
    expect(tab.marker.readPendingRevocation()).not.toBeNull();
    expect(server.rows()).toEqual([["change-password", 0, "C1", "C1"]]);
    await at(25_000);
    expect(server.rows()).toEqual([
      ["change-password", 0, "C1", "C1"],
      ["logout", 25_000, "C1", "Q1"],
    ]);
    expect(shift.value).toBe("definitive");
    expect(tab.marker.readPendingRevocation()).toBeNull();
    expect([...server.state.revoked]).toEqual(["Q"]);
    expect((change.error as Error).name).toBe("AuthSessionChangedError");
    // No live same-account cookie is left to sign anyone back in.
    await at(60_000);
    const relaunch = track(tab.api.refreshSessionDetailed());
    await at(60_000);
    expect(server.rows().at(-1)).toEqual(["refresh", 60_000, null, null]);
    expect(relaunch.value).toEqual({ kind: "rejected" });
  });

  // T39
  it("the same with the sign-out answered 503: the marker stays, nothing refreshes Q1, and the cookie-only retry ends it", async () => {
    const server = farmApi();
    vi.stubGlobal("fetch", server.fetch);
    const tab = await openTab();
    tab.api.setAccessToken(accessFor("C1"), WORKER);
    server.plans.changePassword.push(after(25_000));
    server.plans.logout.push({ kind: "status", status: 503 });

    track(
      tab.api.apiFetch("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({ current_password: "old", new_password: "new" }),
      }),
    );
    await at(1_000);
    const shift = endShift(tab);
    await at(25_000);
    expect(server.rows().at(-1)).toEqual(["logout", 25_000, "C1", "Q1"]);
    expect(shift.value).toBe("transient");
    expect(tab.marker.readPendingRevocation()).not.toBeNull();
    expect(server.state.jar).toBe("Q1");
    expect(server.state.revoked.size).toBe(0);

    await at(60_000);
    const relaunch = track(tab.api.refreshSessionDetailed());
    await at(60_000);
    // The marker blocks the refresh: nothing is sent.
    expect(relaunch.value).toEqual({ kind: "unavailable" });
    expect(server.of("refresh")).toEqual([]);

    await at(61_000);
    const retry = track(tab.api.revokeRefreshCookieOnly());
    await at(61_000);
    expect(server.rows().at(-1)).toEqual(["logout", 61_000, null, "Q1"]);
    expect(retry.value).toBe("definitive");
    expect(tab.marker.readPendingRevocation()).toBeNull();
    expect([...server.state.revoked]).toEqual(["Q"]);
  });
});
