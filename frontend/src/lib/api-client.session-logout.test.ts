import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  apiFetch,
  currentRequestScope,
  logoutCurrentSession,
  refreshSessionDetailed,
  revokeRefreshCookieOnly,
  setAccessToken,
  setCurrentFarmId,
  settlePendingRevocation,
} from "@/lib/api-client";

beforeEach(() => {
  setAccessToken("old-session", 7); setCurrentFarmId("3");
});
afterEach(() => {
  setAccessToken(null); setCurrentFarmId(null); vi.unstubAllGlobals(); localStorage.clear();
});

it("sends the owning bearer without a cookie lock even when local teardown follows immediately", async () => {
  let resolve!: (response: Response) => void;
  const gate = new Promise<Response>(done => { resolve = done; });
  const requestLock = vi.fn(() => { throw new Error("Exact-family revocation must not acquire the cookie lock"); });
  vi.stubGlobal("navigator", { locks: { request: requestLock }, onLine: true });
  const send = vi.fn<typeof fetch>(() => gate);
  vi.stubGlobal("fetch", send);
  const request = apiFetch("/api/auth/logout-session", { method: "POST" });
  // Match AuthProvider: local identity clears immediately, while the network
  // revokes only the bearer captured by this old session.
  setAccessToken(null); setCurrentFarmId(null);
  expect(send).toHaveBeenCalledTimes(1);
  expect(requestLock).not.toHaveBeenCalled();
  const [, init] = send.mock.calls[0]!;
  expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer old-session");
  expect(init?.credentials).toBe("omit");
  setAccessToken("replacement-session", 8); setCurrentFarmId("4");
  resolve(new Response("{}", { headers: { "Content-Type": "application/json" } }));
  await expect(request).rejects.toHaveProperty("name", "AuthSessionChangedError");
  expect(currentRequestScope()).toMatchObject({ actorScope: "8", farmScope: "4" });
  expect(send).toHaveBeenCalledTimes(1);
});

it.each(["/api/auth/logout-session", "/api/auth/logout-session/", "/api/auth/logout-session?reason=cancel"])("does not refresh or replace authority when an exact revocation is rejected: %s", async (path) => {
  const send = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ detail: "Expired session" }), {
    status: 401, headers: { "Content-Type": "application/json" },
  }));
  vi.stubGlobal("fetch", send);
  await expect(apiFetch(path, { method: "POST" })).rejects.toMatchObject({ status: 401 });
  expect(send).toHaveBeenCalledTimes(1);
  expect(send.mock.calls[0]?.[1]?.credentials).toBe("omit");
  expect(currentRequestScope()).toMatchObject({ actorScope: "7", farmScope: "3" });
});

// security-07: the cookie-only revocation that finishes an End shift the
// server never heard. The marker key is written literally: it is the durable
// contract a tablet carries across reloads.
const MARKER = "herdly.pendingRevocation.v1";

function markPending(id = "end-shift"): void {
  localStorage.setItem(MARKER, JSON.stringify({ userId: 7, at: Date.now(), id }));
}

function lockedFetch(answer: () => Promise<Response>) {
  const order: string[] = [];
  const requestLock = vi.fn(async (name: string, _options: unknown, callback: () => Promise<unknown>) => {
    order.push(`lock:${name}`);
    const result = await callback();
    order.push("unlock");
    return result;
  });
  vi.stubGlobal("navigator", { locks: { request: requestLock }, onLine: true });
  const send = vi.fn<typeof fetch>(async () => {
    order.push("fetch");
    return answer();
  });
  vi.stubGlobal("fetch", send);
  return { order, requestLock, send };
}

it("revokeRefreshCookieOnly sends a bearer-less, cookie-bearing logout under the auth-cookie lock", async () => {
  markPending();
  // A cookie-free tablet-setup bearer may be installed: it must never ride
  // along, or the server would revoke that session instead of the cookie's.
  setAccessToken("setup-session", 4);
  const { order, requestLock, send } = lockedFetch(async () => new Response(null, { status: 204 }));
  await expect(revokeRefreshCookieOnly()).resolves.toBe("definitive");
  expect(requestLock).toHaveBeenCalledTimes(1);
  expect(requestLock.mock.calls[0]?.[0]).toBe("goatfarm-auth-refresh");
  expect(order).toEqual(["lock:goatfarm-auth-refresh", "fetch", "unlock"]);
  const [path, init] = send.mock.calls[0]!;
  expect(path).toBe("/api/auth/logout");
  expect(init?.method).toBe("POST");
  expect(init?.credentials).toBe("include");
  const headers = new Headers(init?.headers);
  expect(headers.get("Authorization")).toBeNull();
  expect(headers.get("X-Farm-Id")).toBeNull();
  expect(localStorage.getItem(MARKER)).toBeNull();
  // The installed session is untouched.
  expect(currentRequestScope()).toMatchObject({ actorScope: "4" });
});

it.each([
  ["204", () => new Response(null, { status: 204 }), "definitive"],
  ["401 JSON", () => Response.json({ detail: "Invalid" }, { status: 401 }), "definitive"],
  ["403 JSON", () => Response.json({ detail: "Untrusted origin" }, { status: 403 }), "definitive"],
  ["400 without a body", () => new Response(null, { status: 400 }), "definitive"],
  ["503", () => Response.json({ detail: "Unavailable" }, { status: 503 }), "transient"],
  ["500", () => new Response(null, { status: 500 }), "transient"],
  ["408", () => new Response(null, { status: 408 }), "transient"],
  ["429", () => Response.json({ detail: "Slow down" }, { status: 429 }), "transient"],
  ["a captive portal's 200 page", () => new Response("<html>Sign in to Wi-Fi</html>", { status: 200, headers: { "Content-Type": "text/html" } }), "transient"],
  ["a proxy's 403 page", () => new Response("<html>Blocked</html>", { status: 403, headers: { "Content-Type": "text/html" } }), "transient"],
] as const)("classifies %s as %s and clears the marker only when definitive", async (_label, answer, expected) => {
  markPending();
  lockedFetch(async () => answer());
  await expect(revokeRefreshCookieOnly()).resolves.toBe(expected);
  expect(localStorage.getItem(MARKER) === null).toBe(expected === "definitive");
});

it("keeps the marker when the request never reaches the server", async () => {
  markPending();
  lockedFetch(async () => { throw new TypeError("Failed to fetch"); });
  await expect(revokeRefreshCookieOnly()).resolves.toBe("transient");
  expect(localStorage.getItem(MARKER)).not.toBeNull();
});

it("sends nothing when no revocation is pending", async () => {
  const { send, requestLock } = lockedFetch(async () => new Response(null, { status: 204 }));
  await expect(revokeRefreshCookieOnly()).resolves.toBe("none");
  expect(send).not.toHaveBeenCalled();
  expect(requestLock).not.toHaveBeenCalled();
});

it("leaves a marker written after its read in place", async () => {
  markPending("first");
  let resolve!: (response: Response) => void;
  const gate = new Promise<Response>((done) => { resolve = done; });
  lockedFetch(() => gate);
  const revocation = revokeRefreshCookieOnly();
  await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  // A second sign-out wrote a newer marker while this answer was on the wire.
  markPending("second");
  resolve(new Response(null, { status: 204 }));
  await expect(revocation).resolves.toBe("definitive");
  expect(localStorage.getItem(MARKER)).toContain("second");
});

it("never refreshes while a revocation is pending", async () => {
  markPending();
  const { send } = lockedFetch(async () => Response.json({ access_token: "a.b.c", user: { id: 7, email: "w@farm.in", name: null } }));
  setAccessToken(null);
  await expect(refreshSessionDetailed()).resolves.toEqual({ kind: "unavailable" });
  expect(send).not.toHaveBeenCalled();
});

it("stands aside for a sign-in whose new cookie is already on its way", async () => {
  markPending();
  setAccessToken(null); setCurrentFarmId(null);
  let resolveLogin!: (response: Response) => void;
  const loginAnswer = new Promise<Response>((done) => { resolveLogin = done; });
  const { send } = lockedFetch(() => loginAnswer);
  const login = apiFetch("/api/auth/worker-login", { method: "POST", body: "{}" });
  await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  // The worker's PIN sign-in holds the cookie lock: revoking after it would
  // end the NEW session, so the revocation waits for the next chance.
  await expect(revokeRefreshCookieOnly()).resolves.toBe("superseded");
  expect(send).toHaveBeenCalledTimes(1);
  resolveLogin(Response.json({ access_token: "a.b.c", token_type: "bearer", user: { id: 9, email: "w@farm.in", name: null } }));
  await login;
  // The answer's cookie replaced the one the marker was owed for, so the
  // marker went with it, inside the lock and before the caller ever reaches
  // signIn(): a retry in that gap must find nothing to revoke.
  expect(localStorage.getItem(MARKER)).toBeNull();
  await expect(revokeRefreshCookieOnly()).resolves.toBe("none");
  expect(send).toHaveBeenCalledTimes(1);
});

// security-07, verification round 1: which sign-in answers supersede the
// owed revocation the moment they arrive, and which leave it owed.
function challengeToken(claims: Record<string, unknown>): string {
  const segment = btoa(JSON.stringify(claims)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `eyJhbGciOiJSUzI1NiJ9.${segment}.signature`;
}

const SESSION_ANSWER = () =>
  Response.json({ access_token: "a.b.c", token_type: "bearer", user: { id: 9, email: "w@farm.in", name: null } });

it.each([
  ["a PIN sign-in", "/api/auth/worker-login", { membership_id: 21, pin: "4321" }, SESSION_ANSWER, true],
  ["a registration", "/api/auth/register", { email: "o@farm.in", password: "x" }, SESSION_ANSWER, true],
  ["a manager's password sign-in", "/api/auth/login", { email: "m@farm.in", password: "x" }, SESSION_ANSWER, true],
  ["a manager's TOTP exchange", "/api/auth/totp/challenge", { mfa_token: challengeToken({ sub: "2", tablet_setup: false }), code: "123456" }, SESSION_ANSWER, true],
  ["a TOTP exchange for a challenge minted before the claim existed", "/api/auth/totp/challenge", { mfa_token: challengeToken({ sub: "2" }), code: "123456" }, SESSION_ANSWER, true],
  ["a password step answered with a TOTP challenge (no cookie yet)", "/api/auth/login", { email: "m@farm.in", password: "x" }, () => Response.json({ mfa_token: challengeToken({ sub: "2" }) }), false],
  ["the cookie-free tablet setup's password step", "/api/auth/login", { email: "m@farm.in", password: "x", tablet_setup: true }, SESSION_ANSWER, false],
  ["a password step whose tablet_setup flag is not a plain false", "/api/auth/login", { email: "m@farm.in", password: "x", tablet_setup: "true" }, SESSION_ANSWER, false],
  ["the cookie-free tablet setup's TOTP exchange","/api/auth/totp/challenge", { mfa_token: challengeToken({ sub: "2", tablet_setup: true }), code: "123456" }, SESSION_ANSWER, false],
  ["a TOTP exchange whose challenge cannot be read", "/api/auth/totp/challenge", { mfa_token: "not-a-jwt", code: "123456" }, SESSION_ANSWER, false],
  ["a wrong PIN", "/api/auth/worker-login", { membership_id: 21, pin: "1111" }, () => Response.json({ detail: "Invalid PIN." }, { status: 401 }), false],
  ["a hotspot page answering a PIN sign-in", "/api/auth/worker-login", { membership_id: 21, pin: "4321" }, () => new Response("<html>Wi-Fi</html>", { status: 200, headers: { "Content-Type": "text/html" } }), false],
] as const)("%s: the owed revocation is superseded at once only when the answer set a new cookie", async (_label, path, body, answer, replaces) => {
  markPending();
  setAccessToken(null); setCurrentFarmId(null);
  const { send } = lockedFetch(async () => answer());
  await apiFetch(path, { method: "POST", body: JSON.stringify(body) }).catch(() => undefined);
  expect(send).toHaveBeenCalledTimes(1);
  expect(localStorage.getItem(MARKER) === null).toBe(replaces);
});

it("a sign-out written while the sign-in was on the wire is left to its own attempt", async () => {
  markPending("first");
  setAccessToken(null); setCurrentFarmId(null);
  let resolveLogin!: (response: Response) => void;
  const { send } = lockedFetch(() => new Promise<Response>((done) => { resolveLogin = done; }));
  const login = apiFetch("/api/auth/worker-login", { method: "POST", body: "{}" });
  await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  markPending("second");
  resolveLogin(SESSION_ANSWER());
  await login;
  expect(localStorage.getItem(MARKER)).toContain("second");
});

it("another tab's revocation queued behind a PIN sign-in finds nothing to revoke once the new cookie has landed", async () => {
  markPending();
  setAccessToken(null); setCurrentFarmId(null);
  // One origin-wide Web Lock, granted in request order, shared by two tabs.
  let tail: Promise<unknown> = Promise.resolve();
  const requestLock = vi.fn((_name: string, _options: unknown, callback: () => Promise<unknown>) => {
    const turn = tail.then(() => callback());
    tail = turn.catch(() => undefined);
    return turn;
  });
  vi.stubGlobal("navigator", { locks: { request: requestLock }, onLine: true });
  let resolveLogin!: (response: Response) => void;
  const send = vi.fn<typeof fetch>((input) =>
    String(input) === "/api/auth/worker-login"
      ? new Promise<Response>((done) => { resolveLogin = done; })
      : Promise.resolve(new Response(null, { status: 204 })),
  );
  vi.stubGlobal("fetch", send);
  const login = apiFetch("/api/auth/worker-login", { method: "POST", body: "{}" });
  await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  // The other tab has its own API client (its own in-flight counters) and
  // shares only the marker and the lock.
  vi.resetModules();
  const otherTab = await import("@/lib/api-client");
  const queued = otherTab.revokeRefreshCookieOnly();
  await vi.waitFor(() => expect(requestLock).toHaveBeenCalledTimes(2));
  resolveLogin(SESSION_ANSWER());
  await login;
  await expect(queued).resolves.toBe("none");
  expect(send.mock.calls.map(([input]) => String(input))).toEqual(["/api/auth/worker-login"]);
  expect(localStorage.getItem(MARKER)).toBeNull();
});

it("settlePendingRevocation gives up waiting after its budget and returns pending", async () => {
  markPending();
  let answer!: (response: Response) => void;
  lockedFetch(() => new Promise<Response>((resolve) => { answer = resolve; }));
  await expect(settlePendingRevocation(20)).resolves.toBe("pending");
  expect(localStorage.getItem(MARKER)).not.toBeNull();
  // The attempt carries on in the background and still settles the marker.
  const flight = revokeRefreshCookieOnly();
  answer(new Response(null, { status: 204 }));
  await expect(flight).resolves.toBe("definitive");
  expect(localStorage.getItem(MARKER)).toBeNull();
});

it("settlePendingRevocation answers at once when nothing is pending", async () => {
  const { send } = lockedFetch(async () => new Response(null, { status: 204 }));
  await expect(settlePendingRevocation()).resolves.toBe("none");
  expect(send).not.toHaveBeenCalled();
});

it("settlePendingRevocation does not wait on the network while the device reports offline", async () => {
  markPending();
  const { send } = lockedFetch(async () => new Response(null, { status: 204 }));
  vi.stubGlobal("navigator", { locks: { request: vi.fn() }, onLine: false });
  await expect(settlePendingRevocation()).resolves.toBe("pending");
  expect(send).not.toHaveBeenCalled();
  expect(localStorage.getItem(MARKER)).not.toBeNull();
});

it("settlePendingRevocation reports the revocation's own answer when it arrives in time", async () => {
  markPending();
  lockedFetch(async () => new Response(null, { status: 204 }));
  await expect(settlePendingRevocation()).resolves.toBe("definitive");
  expect(localStorage.getItem(MARKER)).toBeNull();
});

it("a revocation that cannot get the cookie lock stays pending", async () => {
  markPending();
  vi.stubGlobal("navigator", {
    locks: { request: vi.fn(async () => { throw new DOMException("Lock manager unavailable", "InvalidStateError"); }) },
    onLine: true,
  });
  const send = vi.fn<typeof fetch>();
  vi.stubGlobal("fetch", send);
  await expect(revokeRefreshCookieOnly()).resolves.toBe("transient");
  expect(send).not.toHaveBeenCalled();
  expect(localStorage.getItem(MARKER)).not.toBeNull();
});

it("concurrent callers share one cookie-only revocation", async () => {
  markPending();
  const { send } = lockedFetch(async () => new Response(null, { status: 204 }));
  const [first, second] = await Promise.all([revokeRefreshCookieOnly(), revokeRefreshCookieOnly()]);
  expect(first).toBe("definitive");
  expect(second).toBe("definitive");
  expect(send).toHaveBeenCalledTimes(1);
});

function heldLock() {
  let grant!: () => void;
  const requestLock = vi.fn(
    (_name: string, _options: unknown, callback: () => Promise<unknown>) =>
      new Promise((resolve, reject) => {
        // Like Web Locks: a callback that throws rejects the request.
        grant = () => { Promise.resolve().then(callback).then(resolve, reject); };
      }),
  );
  vi.stubGlobal("navigator", { locks: { request: requestLock }, onLine: true });
  return { grant: () => grant() };
}

it("signOut's logout carries the bearer it captured, even after the local teardown", async () => {
  const lock = heldLock();
  const send = vi.fn<typeof fetch>(async () => new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", send);
  const outcome = logoutCurrentSession();
  setAccessToken(null); setCurrentFarmId(null);
  lock.grant();
  await expect(outcome).resolves.toBe("definitive");
  const [path, init] = send.mock.calls[0]!;
  expect(path).toBe("/api/auth/logout");
  expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer old-session");
  expect(init?.credentials).toBe("include");
});

it("signOut's logout is never sent once a newer session is installed", async () => {
  const lock = heldLock();
  const send = vi.fn<typeof fetch>(async () => new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", send);
  const outcome = logoutCurrentSession();
  setAccessToken(null);
  setAccessToken("replacement-session", 8);
  lock.grant();
  await expect(outcome).resolves.toBe("superseded");
  expect(send).not.toHaveBeenCalled();
});

it.each([
  ["a network error", async () => { throw new TypeError("Failed to fetch"); }, "transient"],
  ["a 503", async () => Response.json({ detail: "Unavailable" }, { status: 503 }), "transient"],
  ["a 401 for a cookie of another account", async () => Response.json({ detail: "Refresh cookie and bearer token identify different accounts" }, { status: 401 }), "cookie-mismatch"],
  ["a 403", async () => Response.json({ detail: "Untrusted origin" }, { status: 403 }), "definitive"],
  ["a captive portal's page", async () => new Response("<html>Wi-Fi</html>", { status: 200, headers: { "Content-Type": "text/html" } }), "transient"],
] as const)("classifies signOut's logout answer: %s", async (_label, answer, expected) => {
  const lock = heldLock();
  vi.stubGlobal("fetch", vi.fn<typeof fetch>(answer));
  const outcome = logoutCurrentSession();
  setAccessToken(null);
  lock.grant();
  await expect(outcome).resolves.toBe(expected);
});
