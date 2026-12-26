/**
 * security-12, independent verification (round 2): the shift handover on the
 * shed tablet, through the real worker shell, the real PIN pad, the real
 * AuthProvider and the real API client.
 *
 * Ravi's tablet wakes after 30 idle minutes: his installed access token is
 * stale, the board's next read gets a 401, and the renewal (POST
 * /api/auth/refresh) goes out on a weak signal, holding the auth-cookie lock
 * until it is answered or its 20 s cap. Ravi taps End shift a second later and
 * hands the tablet to Lakshmi, who taps her name and types her PIN while the
 * renewal is still out. What must hold:
 * - Ravi's sign-out reaches the server as soon as the renewal lets the lock
 *   go, with the bearer installed at the tap, and ends his whole session
 *   (family C) whichever of its cookies the jar holds then;
 * - Lakshmi's PIN sign-in waits behind it (never ahead of it, so her new
 *   cookie is never the one Ravi's sign-out presents), then signs her in and
 *   opens her board, with no error and no "back online" note on an online
 *   tablet;
 * - a PIN attempt Lakshmi abandons while it waits is never sent.
 *
 * fetch is stubbed (bypassing msw) with a small model of the API and the
 * tablet's cookie jar: refresh rotates one-time cookies (a consumed one gets
 * its unused successor back inside the 30 s grace, anything else revokes the
 * family and raises the stolen-session alarm); logout revokes the presented
 * cookie's whole family when the server hears it and empties the jar when its
 * answer lands; worker-login mints a family per worker. Like a browser, an
 * aborted request's late answer is dropped, and a request whose signal is
 * already aborted never leaves the tablet. Once the board is up, setTimeout,
 * clearTimeout and Date are faked; fake-indexeddb still answers through the
 * real setImmediate, so each click is followed by a few real turns.
 */

import { IDBFactory } from "fake-indexeddb";
import { act, fireEvent, screen } from "@testing-library/react";
import { usePathname } from "next/navigation";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import { clearPendingRevocation, readPendingRevocation } from "@/lib/pending-revocation";
import { clearWorkerOutboxBackoff } from "@/lib/worker-outbox";
import { TEST_CAPABILITIES } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerLoginPage from "./login/page";
import { WorkerShell } from "./layout";

const { replace, navState } = vi.hoisted(() => {
  const navState = { pathname: "/worker" };
  // A Next navigation keeps the /worker layout mounted and swaps the page.
  const replace = vi.fn((path: string) => {
    navState.pathname = path;
  });
  return { replace, navState };
});

vi.mock("next/navigation", () => {
  const router = { replace, push: vi.fn(), prefetch: vi.fn() };
  return {
    useRouter: () => router,
    usePathname: () => navState.pathname,
    useSearchParams: () => new URLSearchParams(),
    useParams: () => ({}),
  };
});

interface Person {
  id: number;
  email: string;
  name: string;
  must_change_password: boolean;
}

const RAVI: Person = { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false };
const LAKSHMI: Person = { id: 10, email: "lakshmi@farm.in", name: "Lakshmi", must_change_password: false };
/** Roster membership -> the worker, and the refresh family a PIN sign-in mints. */
const MEMBERS: Record<number, { person: Person; family: string }> = {
  21: { person: RAVI, family: "E" },
  22: { person: LAKSHMI, family: "D" },
};
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const GRACE_MS = 30_000;
/** Ravi's bearer, installed at launch with cookie C2; stale after 30 idle minutes. */
const RAVI_STALE = "Bearer C2.grant";

type Delivery =
  | { kind: "prompt" }
  | { kind: "after"; ms: number }
  /** The server committed; its answer never comes back. */
  | { kind: "lost" }
  /** The server answered this status and did nothing. */
  | { kind: "status"; status: number };

const PROMPT: Delivery = { kind: "prompt" };
const LOST: Delivery = { kind: "lost" };

interface Sent {
  route: string;
  /** Milliseconds after the renewal went out. */
  at: number;
  authorization: string | null;
  cookie: string | null;
  /** When its signal cut it off while it was still unanswered. */
  abortedAt: number | null;
}

/** The API and the tablet's cookie jar (see the file comment). */
let model: {
  jar: string | null;
  serials: Map<string, number>;
  ownerOf: Map<string, Person>;
  consumedAt: Map<string, number>;
  successorOf: Map<string, string>;
  revoked: Set<string>;
  /** auth.refresh.family_revoked events (the stolen-session alarm). */
  alarms: number;
  /** Access tokens that expired after 30 idle minutes. */
  stale: Set<string>;
  t0: number;
  plans: { refresh: Delivery[]; logout: Delivery[]; workerLogin: Delivery[] };
  sent: Sent[];
  /** Requests made with an already-aborted signal: they never left. */
  unsent: Array<{ route: string; at: number }>;
};

function now(): number {
  return Date.now() - model.t0;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mint(family: string, person: Person): string {
  const serial = (model.serials.get(family) ?? 0) + 1;
  model.serials.set(family, serial);
  model.ownerOf.set(family, person);
  return `${family}${serial}`;
}

function familyOf(cookieOrToken: string): string {
  return cookieOrToken.charAt(0);
}

/** POST /api/auth/refresh on the server, committed when it is heard. */
function rotate(cookie: string | null): string | null {
  if (cookie === null) return null;
  const family = familyOf(cookie);
  if (model.revoked.has(family) || !model.ownerOf.has(family)) return null;
  const consumed = model.consumedAt.get(cookie);
  if (consumed === undefined) {
    model.consumedAt.set(cookie, Date.now());
    const next = mint(family, model.ownerOf.get(family)!);
    model.successorOf.set(cookie, next);
    return next;
  }
  const next = model.successorOf.get(cookie);
  if (next !== undefined && Date.now() - consumed <= GRACE_MS && !model.consumedAt.has(next)) {
    return next;
  }
  model.revoked.add(family);
  model.alarms += 1;
  return null;
}

/** A bearer the server would accept: minted by it, live family, not expired. */
function validBearer(authorization: string | null): boolean {
  const token = authorization?.replace(/^Bearer /, "") ?? null;
  if (token === null || !token.endsWith(".grant")) return false;
  return !model.stale.has(token) && !model.revoked.has(familyOf(token));
}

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
        entry.abortedAt = now();
        reject(signal.reason ?? new DOMException("The operation was aborted.", "AbortError"));
      },
      { once: true },
    );
    if (delivery.kind === "after") setTimeout(arrive, delivery.ms);
    else if (delivery.kind === "status") {
      done = true;
      resolve(json(delivery.status, { detail: "The service is restarting." }));
    } else if (delivery.kind === "prompt") arrive();
  });
}

function fakeApi(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const path = String(input);
  const route = path.split("?", 1)[0];
  const method = (init?.method ?? "GET").toUpperCase();
  const signal = init?.signal ?? null;
  // A request whose signal is already aborted never leaves the tablet.
  if (signal?.aborted) {
    model.unsent.push({ route, at: now() });
    return Promise.reject(signal.reason ?? new DOMException("The operation was aborted.", "AbortError"));
  }
  const cookie = init?.credentials === "omit" ? null : model.jar;
  const authorization = new Headers(init?.headers).get("Authorization");
  const entry: Sent = { route, at: now(), authorization, cookie, abortedAt: null };
  model.sent.push(entry);
  if (route === "/api/auth/refresh") {
    const delivery = model.plans.refresh.shift() ?? PROMPT;
    const next = delivery.kind === "status" ? null : rotate(cookie);
    return deliver(entry, signal, delivery, () => {
      if (next === null) return json(401, { detail: "Invalid or expired refresh token" });
      model.jar = next;
      return json(200, {
        access_token: `${next}.grant`,
        token_type: "bearer",
        user: model.ownerOf.get(familyOf(next)),
      });
    });
  }
  if (route === "/api/auth/logout") {
    const delivery = model.plans.logout.shift() ?? PROMPT;
    // Logout is a family boundary: the whole family, from any of its cookies.
    if (delivery.kind !== "status" && cookie !== null) model.revoked.add(familyOf(cookie));
    return deliver(entry, signal, delivery, () => {
      model.jar = null;
      return new Response(null, { status: 204 });
    });
  }
  if (route === "/api/auth/worker-login") {
    const body = JSON.parse(String(init?.body)) as { membership_id: number };
    const member = MEMBERS[body.membership_id];
    const delivery = model.plans.workerLogin.shift() ?? PROMPT;
    const next = delivery.kind === "status" ? null : mint(member.family, member.person);
    return deliver(entry, signal, delivery, () => {
      if (next === null) return json(503, { detail: "The service is restarting." });
      model.jar = next;
      return json(200, { access_token: `${next}.grant`, token_type: "bearer", user: member.person });
    });
  }
  if (route === "/api/auth/worker-roster") {
    return Promise.resolve(
      json(200, {
        items: [
          { membership_id: 21, display_name: "Ravi" },
          { membership_id: 22, display_name: "Lakshmi" },
        ],
        next_after_membership_id: null,
      }),
    );
  }
  // A saved duty is never accepted here, so it stays unsent.
  if (route.startsWith("/api/tasks/") && method === "POST") {
    return Promise.resolve(json(503, { detail: "The service is restarting." }));
  }
  if (!validBearer(authorization)) {
    return Promise.resolve(json(401, { detail: "Could not validate credentials" }));
  }
  if (route === "/api/auth/farms") return Promise.resolve(json(200, FARMS));
  if (route === "/api/auth/permissions") {
    return Promise.resolve(
      json(200, { is_owner: false, permissions: ["tasks.view", "tasks.complete"], capabilities: TEST_CAPABILITIES }),
    );
  }
  return Promise.resolve(json(200, []));
}

function SessionProbe() {
  const { user } = useAuth();
  return <span data-testid="session-user">{user?.email ?? "signed out"}</span>;
}

/** The page under the /worker layout, chosen by the current path. */
function WorkerPage() {
  return usePathname() === "/worker/login" ? <WorkerLoginPage /> : <p>duty board</p>;
}

/** A few real event-loop turns: fake-indexeddb answers through setImmediate. */
async function realTurns(count = 20): Promise<void> {
  await act(async () => {
    for (let turn = 0; turn < count; turn += 1) {
      await new Promise<void>((resolve) => setImmediate(resolve));
    }
  });
}

/** Move the faked clock to `ms` after the renewal went out. */
async function advanceTo(ms: number): Promise<void> {
  const current = now();
  if (ms < current) throw new Error(`the timeline went backwards: ${ms} < ${current}`);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms - current);
  });
}

/** [route, sent at, Authorization, cookie presented] of the auth requests. */
function authRows(): Array<[string, number, string | null, string | null]> {
  return model.sent
    .filter((entry) => ["/api/auth/refresh", "/api/auth/logout", "/api/auth/worker-login"].includes(entry.route))
    .map((entry) => [entry.route, entry.at, entry.authorization, entry.cookie]);
}

function sentOf(route: string): Sent[] {
  return model.sent.filter((entry) => entry.route === route);
}

function noticeShown(): boolean {
  return screen.queryByTestId("worker-pending-revocation") !== null;
}

/** Ravi on the board (launched under real timers: the launch rotated C1 to
 *  C2), then 30 idle minutes: his bearer is stale, and the board's next read
 *  starts the renewal, which presents C2 and is delivered as planned. Returns
 *  the End shift button. */
async function staleBoardRenewing(refresh: Delivery): Promise<HTMLElement> {
  renderWithProviders(
    <LanguageProvider>
      <SessionProbe />
      <WorkerShell>
        <WorkerPage />
      </WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
  // The launch runs on real timers: allow for a loaded test machine.
  await screen.findByText(RAVI.email, undefined, { timeout: 4_000 });
  const endShiftButton = await screen.findByTestId("end-shift", undefined, { timeout: 4_000 });
  expect(model.jar).toBe("C2");
  model.stale.add("C2.grant");
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  model.t0 = Date.now();
  model.sent = [];
  model.plans.refresh.push(refresh);
  // The board's read: a 401 for the stale bearer starts the renewal.
  void apiFetch("/api/tasks?mine=true").catch(() => undefined);
  await advanceTo(0);
  expect(authRows()).toEqual([["/api/auth/refresh", 0, null, "C2"]]);
  return endShiftButton;
}

/** Ravi taps End shift: requestEndShift reads the (empty) outbox, then signs out. */
async function endShift(button: HTMLElement): Promise<void> {
  fireEvent.click(button);
  await realTurns();
  await advanceTo(now());
  expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
  expect(replace).toHaveBeenCalledWith("/worker/login");
}

/** Lakshmi taps her name on the PIN pad's roster and types her PIN. */
async function lakshmiTypesHerPin(): Promise<void> {
  await advanceTo(now());
  fireEvent.click(screen.getByRole("button", { name: "Lakshmi" }));
  for (const digit of "2468") fireEvent.click(screen.getByTestId(`pin-key-${digit}`));
  fireEvent.click(screen.getByTestId("pin-sign-in"));
  await advanceTo(now());
}

beforeEach(() => {
  localStorage.setItem("herdly.tabletFarm", "3");
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  clearPendingRevocation();
  vi.stubGlobal("indexedDB", new IDBFactory());
  clearWorkerOutboxBackoff();
  replace.mockClear();
  navState.pathname = "/worker";
  model = {
    jar: "C1",
    serials: new Map([["C", 1]]),
    ownerOf: new Map([["C", RAVI]]),
    consumedAt: new Map(),
    successorOf: new Map(),
    revoked: new Set(),
    alarms: 0,
    stale: new Set(),
    t0: Date.now(),
    plans: { refresh: [], logout: [], workerLogin: [] },
    sent: [],
    unsent: [],
  };
  vi.stubGlobal("fetch", vi.fn(fakeApi));
  // AbortSignal.timeout is not fake-timer driven: run request budgets on
  // whichever setTimeout is current, so they follow the faked clock.
  vi.spyOn(AbortSignal, "timeout").mockImplementation((ms: number) => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(new DOMException("The operation timed out.", "TimeoutError")), ms);
    return controller.signal;
  });
});

afterEach(async () => {
  if (vi.isFakeTimers()) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(180_000);
    });
  }
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  clearPendingRevocation();
});

describe("the shift handover while Ravi's renewal is still out (security-12, round 2)", () => {
  it.each([
    ["whose answer is lost", LOST, 20_000, "C2"],
    ["answered at 18 s", { kind: "after", ms: 18_000 } as Delivery, 18_000, "C3"],
  ])(
    "renewal %s: Ravi's sign-out goes first and ends his session, then Lakshmi's PIN signs her in",
    async (_label, refresh, releasedAt, ravisCookie) => {
      const endShiftButton = await staleBoardRenewing(refresh);
      await advanceTo(1_000);
      await endShift(endShiftButton);
      await advanceTo(5_000);
      await lakshmiTypesHerPin();

      // Waiting behind the renewal and Ravi's sign-out: the pad is busy, says
      // nothing is wrong, and the tablet shows no "back online" note.
      for (const checkpoint of [5_000, 10_000, 15_000, releasedAt - 1]) {
        await advanceTo(checkpoint);
        expect(sentOf("/api/auth/worker-login"), `at ${checkpoint} ms`).toEqual([]);
        expect(screen.getByTestId("pin-sign-in"), `at ${checkpoint} ms`).toBeDisabled();
        expect(screen.queryByRole("alert"), `at ${checkpoint} ms`).toBeNull();
        expect(noticeShown(), `the notice at ${checkpoint} ms`).toBe(false);
        expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
      }
      await advanceTo(releasedAt);
      await realTurns();
      await advanceTo(releasedAt);

      // Ravi's logout first, with his stale bearer from the tap and whichever
      // cookie of his family the jar held; then Lakshmi's sign-in, which
      // presents nothing (the logout's answer emptied the jar).
      expect(authRows()).toEqual([
        ["/api/auth/refresh", 0, null, "C2"],
        ["/api/auth/logout", releasedAt, RAVI_STALE, ravisCookie],
        ["/api/auth/worker-login", releasedAt, null, null],
      ]);
      expect(model.revoked).toEqual(new Set(["C"]));
      expect(model.jar).toBe("D1");
      expect(screen.getByTestId("session-user")).toHaveTextContent(LAKSHMI.email);
      expect(replace).toHaveBeenLastCalledWith("/worker");
      expect(screen.getByText("duty board")).toBeInTheDocument();
      // Lakshmi's requests carry her own grant, never Ravi's (stale or late).
      const later = model.sent.filter((entry) => entry.at >= releasedAt && entry.route !== "/api/auth/logout");
      for (const entry of later) {
        expect(entry.authorization === null || entry.authorization === "Bearer D1.grant", entry.route).toBe(true);
      }
      // The renewal's own token (minted with C3, landed late or never) was
      // never installed: nobody ever sent it.
      expect(model.sent.some((entry) => entry.authorization === "Bearer C3.grant")).toBe(false);
      expect(readPendingRevocation()).toBeNull();
      expect(noticeShown()).toBe(false);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(model.alarms).toBe(0);
    },
  );

  it("Ravi's sign-out answer lost on the dead link: it is given up 15 s after it went, then Lakshmi's PIN signs her in", async () => {
    model.plans.logout.push(LOST);
    const endShiftButton = await staleBoardRenewing(LOST);
    await advanceTo(1_000);
    await endShift(endShiftButton);
    await advanceTo(5_000);
    await lakshmiTypesHerPin();

    await advanceTo(20_000);
    expect(authRows()).toEqual([
      ["/api/auth/refresh", 0, null, "C2"],
      ["/api/auth/logout", 20_000, RAVI_STALE, "C2"],
    ]);
    for (const checkpoint of [25_000, 34_999]) {
      await advanceTo(checkpoint);
      expect(sentOf("/api/auth/logout")[0].abortedAt, `at ${checkpoint} ms`).toBeNull();
      expect(sentOf("/api/auth/worker-login"), `at ${checkpoint} ms`).toEqual([]);
      expect(noticeShown(), `the notice at ${checkpoint} ms`).toBe(false);
      expect(screen.queryByRole("alert"), `at ${checkpoint} ms`).toBeNull();
    }
    await advanceTo(35_000);
    await realTurns();
    await advanceTo(35_000);

    // Its own 15 s ran from when it was sent, not from the tap.
    expect(sentOf("/api/auth/logout")[0].abortedAt).toBe(35_000);
    expect(authRows().at(-1)).toEqual(["/api/auth/worker-login", 35_000, null, "C2"]);
    // The server heard the sign-out (only its answer was lost).
    expect(model.revoked).toEqual(new Set(["C"]));
    expect(screen.getByTestId("session-user")).toHaveTextContent(LAKSHMI.email);
    expect(replace).toHaveBeenLastCalledWith("/worker");
    expect(readPendingRevocation()).toBeNull();
    expect(noticeShown()).toBe(false);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(model.alarms).toBe(0);
  });

  it("a PIN attempt Lakshmi abandons while it waits is never sent; her second one goes right after Ravi's sign-out", async () => {
    const endShiftButton = await staleBoardRenewing(LOST);
    await advanceTo(1_000);
    await endShift(endShiftButton);
    await advanceTo(5_000);
    await lakshmiTypesHerPin();

    // Ten seconds of a disabled Sign in button: she goes back to the names.
    await advanceTo(10_000);
    fireEvent.click(screen.getByRole("button", { name: en["worker.login.title"] }));
    await advanceTo(12_000);
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeEnabled();
    await lakshmiTypesHerPin();
    await advanceTo(19_999);
    expect(sentOf("/api/auth/worker-login")).toEqual([]);
    expect(screen.queryByRole("alert")).toBeNull();

    await advanceTo(20_000);
    await realTurns();
    await advanceTo(20_000);
    // The abandoned attempt reached its turn with its signal already aborted:
    // it never left the tablet. Only the second one went, after the logout.
    expect(model.unsent.filter((entry) => entry.route === "/api/auth/worker-login")).toEqual([
      { route: "/api/auth/worker-login", at: 20_000 },
    ]);
    expect(authRows()).toEqual([
      ["/api/auth/refresh", 0, null, "C2"],
      ["/api/auth/logout", 20_000, RAVI_STALE, "C2"],
      ["/api/auth/worker-login", 20_000, null, null],
    ]);
    expect(model.revoked).toEqual(new Set(["C"]));
    expect(screen.getByTestId("session-user")).toHaveTextContent(LAKSHMI.email);
    expect(replace).toHaveBeenLastCalledWith("/worker");
    expect(readPendingRevocation()).toBeNull();
    expect(noticeShown()).toBe(false);
    expect(model.alarms).toBe(0);
  });
});
