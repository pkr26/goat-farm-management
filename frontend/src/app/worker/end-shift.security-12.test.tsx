/**
 * security-12 repair, through the real worker shell: End shift tapped while
 * the tablet is still renewing its sign-in on a weak signal.
 *
 * The tablet wakes after 30 idle minutes, so its installed access token is
 * stale: the board's next read gets a 401 and the renewal (POST
 * /api/auth/refresh) goes out on the slow link, holding the auth-cookie lock
 * for up to 20 s. Before the repair the End-shift logout's 15 s ran out while
 * it queued behind that renewal: it was never sent, the server kept the
 * worker's session, and the online tablet said the sign-out would finish
 * once it was back online. Here End shift goes through the real WorkerShell
 * (requestEndShift counts the unsent duties first; one unsent duty asks), the
 * real AuthProvider.signOut and the real API client.
 *
 * fetch is stubbed (bypassing msw) with a small model of the API and the
 * tablet's cookie jar. Once the board is up, setTimeout, clearTimeout and
 * Date are faked; fake-indexeddb still answers through the real setImmediate,
 * so each click is followed by a few real turns.
 */

import { IDBFactory } from "fake-indexeddb";
import { act, fireEvent, screen, within } from "@testing-library/react";
import { usePathname } from "next/navigation";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { clearPendingRevocation, readPendingRevocation } from "@/lib/pending-revocation";
import {
  clearWorkerOutboxBackoff,
  persistWorkerOperation,
  readWorkerOutbox,
} from "@/lib/worker-outbox";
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

const RAVI = { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false };
const RAVI_SCOPE = { actorScope: "9", farmScope: "3" };
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
/** The checkpoints, in ms after the renewal went out (End shift is at 1 s). */
const CHECKPOINTS = [3_000, 10_000, 17_000, 19_000, 21_000, 25_000, 40_000];
/** The bearer the launch installed (its refresh rotated C1 to C2). After 30
 *  idle minutes it is stale, and it is what End shift's logout carries. */
const INSTALLED = "Bearer C2.grant";

type Delivery =
  | { kind: "prompt" }
  | { kind: "after"; ms: number }
  /** The server committed; its answer never comes back. */
  | { kind: "lost" }
  /** The server answered this status and did nothing. */
  | { kind: "status"; status: number };

interface Sent {
  route: string;
  /** Milliseconds after the renewal went out. */
  at: number;
  authorization: string | null;
  cookie: string | null;
}

/** The API and the tablet's cookie jar: family C, one cookie per rotation. */
let model: {
  jar: string | null;
  serial: number;
  revoked: boolean;
  /** The installed access token expired after 30 idle minutes. */
  stale: boolean;
  /** No connection: every new request fails at once. */
  offline: boolean;
  t0: number;
  refreshPlan: Delivery[];
  logoutPlan: Delivery[];
  sent: Sent[];
};

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function deliver(signal: AbortSignal | null, delivery: Delivery, land: () => Response): Promise<Response> {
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
  const signal = init?.signal ?? null;
  // A request whose signal is already aborted never leaves the tablet.
  if (signal?.aborted) {
    return Promise.reject(signal.reason ?? new DOMException("The operation was aborted.", "AbortError"));
  }
  if (model.offline) return Promise.reject(new TypeError("Failed to fetch"));
  const cookie = init?.credentials === "omit" ? null : model.jar;
  const authorization = new Headers(init?.headers).get("Authorization");
  model.sent.push({ route, at: Date.now() - model.t0, authorization, cookie });
  if (route === "/api/auth/refresh") {
    const delivery = model.refreshPlan.shift() ?? { kind: "prompt" };
    // The server rotates the cookie when it hears the request.
    const next = cookie === null || model.revoked ? null : `C${(model.serial += 1)}`;
    return deliver(signal, delivery, () => {
      if (next === null) return json(401, { detail: "Invalid or expired refresh token" });
      model.jar = next;
      return json(200, { access_token: `${next}.grant`, token_type: "bearer", user: RAVI });
    });
  }
  if (route === "/api/auth/logout") {
    const delivery = model.logoutPlan.shift() ?? { kind: "prompt" };
    // Logout is a family boundary: the whole family, from any of its cookies.
    if (delivery.kind !== "status" && cookie !== null) model.revoked = true;
    return deliver(signal, delivery, () => {
      model.jar = null;
      return new Response(null, { status: 204 });
    });
  }
  if (route === "/api/auth/farms") return Promise.resolve(json(200, FARMS));
  if (route === "/api/auth/permissions") {
    return Promise.resolve(
      json(200, { is_owner: false, permissions: ["tasks.view", "tasks.complete"], capabilities: TEST_CAPABILITIES }),
    );
  }
  if (route === "/api/auth/worker-roster") {
    return Promise.resolve(
      json(200, { items: [{ membership_id: 21, display_name: "Ravi" }], next_after_membership_id: null }),
    );
  }
  // A saved duty is never accepted here, so it stays unsent.
  if (route.startsWith("/api/tasks/") && (init?.method ?? "GET").toUpperCase() === "POST") {
    return Promise.resolve(json(503, { detail: "The service is restarting." }));
  }
  if (model.stale) return Promise.resolve(json(401, { detail: "Could not validate credentials" }));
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

async function advanceTo(ms: number): Promise<void> {
  const now = Date.now() - model.t0;
  if (ms < now) throw new Error(`the timeline went backwards: ${ms} < ${now}`);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms - now);
  });
}

function logouts(): Sent[] {
  return model.sent.filter((entry) => entry.route === "/api/auth/logout");
}

function noticeShown(): boolean {
  return screen.queryByTestId("worker-pending-revocation") !== null;
}

/** Ravi on the board (launched under real timers, the jar at C2), then 30
 *  idle minutes: his installed bearer is stale and the board's next read
 *  starts the renewal, which presents C2 and is delivered as planned (the
 *  server rotates C2 to C3 when it hears it). Returns the End shift button. */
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
  await screen.findByText(RAVI.email);
  const endShiftButton = await screen.findByTestId("end-shift");
  expect(model.jar).toBe("C2");
  model.stale = true;
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  model.t0 = Date.now();
  model.sent = [];
  model.refreshPlan.push(refresh);
  // The board's read: a 401 for the stale bearer starts the renewal.
  void apiFetch("/api/tasks?mine=true").catch(() => undefined);
  await advanceTo(0);
  expect(model.sent.map((entry) => [entry.route, entry.at, entry.cookie])).toEqual([
    ["/api/tasks", 0, "C2"],
    ["/api/auth/refresh", 0, "C2"],
  ]);
  return endShiftButton;
}

/** Tap End shift and let requestEndShift read the outbox. */
async function tap(button: HTMLElement): Promise<void> {
  fireEvent.click(button);
  await realTurns();
  await advanceTo(Date.now() - model.t0);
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
    serial: 1,
    revoked: false,
    stale: false,
    offline: false,
    t0: Date.now(),
    refreshPlan: [],
    logoutPlan: [],
    sent: [],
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
  // Let every request reach its budget (a case may already be back on real
  // timers to read the outbox).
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

describe("End shift during a slow renewal, through the worker shell (security-12)", () => {
  // T24
  it.each([
    ["answered at 18 s", { kind: "after", ms: 18_000 } as Delivery, 18_000, "C3"],
    ["whose answer is lost", { kind: "lost" } as Delivery, 20_000, "C2"],
  ])(
    "End shift 1 s into a renewal %s signs Ravi out at once and the server hears it when the renewal lets go",
    async (_label, refresh, sentAt, cookie) => {
      const endShiftButton = await staleBoardRenewing(refresh);
      await advanceTo(1_000);
      await tap(endShiftButton);
      // The tablet is signed out at once, whatever the network does.
      expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
      expect(replace).toHaveBeenCalledWith("/worker/login");

      for (const checkpoint of CHECKPOINTS) {
        await advanceTo(checkpoint);
        expect(noticeShown(), `the notice at ${checkpoint} ms`).toBe(false);
      }
      // One logout, with the stale bearer installed at the tap, presenting the
      // rotated cookie if it landed and the consumed one if not.
      expect(logouts()).toEqual([
        { route: "/api/auth/logout", at: sentAt, authorization: INSTALLED, cookie },
      ]);
      expect(model.revoked).toBe(true);
      expect(readPendingRevocation()).toBeNull();
    },
  );

  // T40
  it("with one unsent duty: End shift asks, confirming signs Ravi out, the logout is sent at 20 s and the duty stays on the tablet", async () => {
    await persistWorkerOperation("/api/tasks/41/complete", undefined, RAVI_SCOPE);
    const endShiftButton = await staleBoardRenewing({ kind: "lost" });
    await advanceTo(1_000);
    await tap(endShiftButton);
    const dialog = screen.getByRole("alertdialog", { name: en["worker.endShiftConfirm.title"] });
    expect(screen.getByTestId("session-user")).toHaveTextContent(RAVI.email);

    await advanceTo(2_000);
    fireEvent.click(within(dialog).getByTestId("end-shift-confirm"));
    await realTurns();
    await advanceTo(2_000);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");

    for (const checkpoint of CHECKPOINTS) {
      await advanceTo(checkpoint);
      expect(noticeShown(), `the notice at ${checkpoint} ms`).toBe(false);
    }
    expect(logouts()).toEqual([
      { route: "/api/auth/logout", at: 20_000, authorization: INSTALLED, cookie: "C2" },
    ]);
    expect(model.revoked).toBe(true);
    expect(readPendingRevocation()).toBeNull();

    vi.useRealTimers();
    const kept = await readWorkerOutbox(RAVI_SCOPE);
    expect(kept.map((record) => [record.path, record.state])).toEqual([
      ["/api/tasks/41/complete", "pending"],
    ]);
  });

  // T25
  it.each([
    ["en", en["worker.endShift.pendingRevocation"]],
    ["te", te["worker.endShift.pendingRevocation"]!],
  ])(
    "a 503 to the queued logout shows the back-online note only once it lands, and the 'online' retry clears it (%s)",
    async (language, note) => {
      localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
      model.logoutPlan.push({ kind: "status", status: 503 }, { kind: "prompt" });
      const endShiftButton = await staleBoardRenewing({ kind: "lost" });
      await advanceTo(1_000);
      await tap(endShiftButton);
      expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");

      for (const checkpoint of [3_000, 10_000, 17_000, 19_000, 19_999]) {
        await advanceTo(checkpoint);
        expect(noticeShown(), `the notice at ${checkpoint} ms`).toBe(false);
      }
      await advanceTo(20_000);
      expect(logouts()).toEqual([
        { route: "/api/auth/logout", at: 20_000, authorization: INSTALLED, cookie: "C2" },
      ]);
      expect(screen.getByTestId("worker-pending-revocation")).toHaveTextContent(note);
      expect(readPendingRevocation()).not.toBeNull();
      expect(model.revoked).toBe(false);

      await advanceTo(25_000);
      await act(async () => {
        window.dispatchEvent(new Event("online"));
      });
      await advanceTo(25_000);
      // The cookie-only retry: no bearer.
      expect(logouts().at(-1)).toEqual({
        route: "/api/auth/logout",
        at: 25_000,
        authorization: null,
        cookie: "C2",
      });
      expect(model.revoked).toBe(true);
      expect(readPendingRevocation()).toBeNull();
      expect(noticeShown()).toBe(false);
    },
  );

  // T26
  it("offline End shift while a renewal that went out before the link dropped is lost: signed out at once, the note from 20 s", async () => {
    const endShiftButton = await staleBoardRenewing({ kind: "lost" });
    await advanceTo(500);
    // The link drops.
    model.offline = true;
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    await advanceTo(1_000);
    await tap(endShiftButton);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
    expect(replace).toHaveBeenCalledWith("/worker/login");
    expect(readPendingRevocation()).not.toBeNull();

    for (const checkpoint of [3_000, 10_000, 17_000, 19_000, 19_999]) {
      await advanceTo(checkpoint);
      // The sign-out is still queued behind the renewal.
      expect(noticeShown(), `the notice at ${checkpoint} ms`).toBe(false);
    }
    for (const checkpoint of [20_000, 21_000, 40_000]) {
      await advanceTo(checkpoint);
      expect(noticeShown(), `the notice at ${checkpoint} ms`).toBe(true);
    }
    // Only the renewal that went out before the link dropped: no refresh
    // was sent after the sign-out was owed.
    expect(model.sent.filter((entry) => entry.route === "/api/auth/refresh")).toHaveLength(1);
    expect(readPendingRevocation()).not.toBeNull();
  });
});
