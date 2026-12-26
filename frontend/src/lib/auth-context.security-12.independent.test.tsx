/**
 * security-12, independent verification (fe-session-transport-2) through the
 * real AuthProvider: the shed tablet's launch and its End shift, with a slow
 * refresh holding the auth-cookie lock.
 *
 * The stubbed fetch is a small model of the API and of the browser's cookie
 * jar: the server commits a refresh the moment it is asked (a consumed cookie
 * gets its unused successor back inside the server's grace; anything else
 * revokes the family and raises the stolen-session alarm), and the answer's
 * Set-Cookie lands only if its request was not aborted first. A request whose
 * signal is already aborted never leaves the browser.
 */

import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { refreshSessionDetailed, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { clearPendingRevocation, readPendingRevocation } from "@/lib/pending-revocation";
import { endOfflineShift } from "@/lib/worker-offline-shift";
import { renderWithProviders } from "@/test/render";

const { replaceMock } = vi.hoisted(() => ({ replaceMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

// Observed as calls; the real implementation still runs.
vi.mock("@/lib/worker-offline-shift", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/worker-offline-shift")>();
  return { ...actual, endOfflineShift: vi.fn(actual.endOfflineShift) };
});

const START = new Date("2026-12-17T06:00:00.000Z");
const WORKER = { id: 7, email: "ravi@farm.test", name: "Ravi" };
const FARMS = [{ id: 1, name: "Nizamabad Farm", location: null, timezone: "Asia/Kolkata", role: null }];

function jwt(claims: Record<string, unknown>): string {
  const payload = globalThis
    .btoa(JSON.stringify(claims))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
  return `header.${payload}.signature`;
}

function accessFor(cookie: string): string {
  return jwt({ sub: String(WORKER.id), cookie });
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Delivery = { kind: "prompt" } | { kind: "after"; ms: number } | { kind: "lost" };

function farmApi({ graceMs }: { graceMs: number }) {
  const state = {
    jar: "C1" as string | null,
    alarms: 0,
    revoked: false,
    sent: [] as Array<{ path: string; at: number; cookie: string | null }>,
  };
  let serial = 1;
  const consumedAt = new Map<string, number>();
  const successorOf = new Map<string, string>();
  const minted = new Set<string>();
  const refreshPlan: Delivery[] = [];

  function rotate(cookie: string | null): string | null {
    if (cookie === null || state.revoked) return null;
    const consumed = consumedAt.get(cookie);
    if (consumed === undefined) {
      consumedAt.set(cookie, Date.now());
      serial += 1;
      const next = `C${serial}`;
      successorOf.set(cookie, next);
      minted.add(accessFor(next));
      return next;
    }
    const next = successorOf.get(cookie);
    if (next !== undefined && Date.now() - consumed <= graceMs && !consumedAt.has(next)) {
      return next;
    }
    state.revoked = true;
    state.alarms += 1;
    return null;
  }

  const fetchStub = vi.fn((input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = String(input);
    const signal = init?.signal ?? null;
    if (signal?.aborted) {
      return Promise.reject(
        signal.reason ?? new DOMException("The operation was aborted.", "AbortError"),
      );
    }
    const cookie = init?.credentials === "omit" ? null : state.jar;
    state.sent.push({ path, at: Date.now() - START.getTime(), cookie });
    if (path === "/api/auth/refresh") {
      const next = rotate(cookie);
      const delivery = refreshPlan.shift() ?? { kind: "prompt" };
      return new Promise<Response>((resolve, reject) => {
        let done = false;
        const arrive = () => {
          if (done || signal?.aborted) return;
          done = true;
          if (next === null) {
            resolve(json(401, { detail: "Invalid or expired refresh token" }));
            return;
          }
          state.jar = next;
          resolve(json(200, { access_token: accessFor(next), token_type: "bearer", user: WORKER }));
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
        if (delivery.kind === "prompt") arrive();
        else if (delivery.kind === "after") setTimeout(arrive, delivery.ms);
      });
    }
    if (path === "/api/auth/logout") {
      // Logout is a family boundary: the cookie's whole family is revoked.
      if (cookie !== null) state.revoked = true;
      state.jar = null;
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const bearer = new Headers(init?.headers).get("Authorization")?.replace(/^Bearer /, "");
    if (bearer === undefined || !minted.has(bearer)) {
      return Promise.resolve(json(401, { detail: "Could not validate credentials" }));
    }
    if (path === "/api/auth/farms") return Promise.resolve(json(200, FARMS));
    return Promise.resolve(json(200, []));
  });

  return {
    fetch: fetchStub,
    state,
    refreshPlan,
    presented: () =>
      state.sent.filter((entry) => entry.path === "/api/auth/refresh").map((entry) => entry.cookie),
  };
}

function Probe() {
  const auth = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(auth.loading)}</span>
      <span data-testid="user">{auth.user ? auth.user.email : "none"}</span>
      <button onClick={() => void auth.signOut({ redirectTo: "/worker/login" })}>end-shift</button>
    </div>
  );
}

async function at(ms: number): Promise<void> {
  const now = Date.now() - START.getTime();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms - now);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(START);
  vi.stubGlobal("navigator", undefined);
  // AbortSignal.timeout is not fake-timer driven: route request budgets
  // through the faked setTimeout so they run on the test's clock.
  vi.spyOn(AbortSignal, "timeout").mockImplementation((ms: number) => {
    const controller = new AbortController();
    setTimeout(
      () => controller.abort(new DOMException("The operation timed out.", "TimeoutError")),
      ms,
    );
    return controller.signal;
  });
  setAccessToken(null);
  setCurrentFarmId(null);
  clearPendingRevocation();
  replaceMock.mockClear();
  vi.mocked(endOfflineShift).mockClear();
});

afterEach(async () => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(180_000);
  });
  vi.useRealTimers();
  setAccessToken(null);
  setCurrentFarmId(null);
  clearPendingRevocation();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("security-12 through AuthProvider", () => {
  it.each([
    ["the shipped 30 s grace", 30_000],
    ["an older API's 3 s grace", 3_000],
  ])(
    "a launch whose refresh is answered at 15 s signs the worker in on the launch's second try, with no replay, no alarm and the offline shift kept (%s)",
    async (_label, graceMs) => {
      const server = farmApi({ graceMs });
      vi.stubGlobal("fetch", server.fetch);
      server.refreshPlan.push({ kind: "after", ms: 15_000 });

      renderWithProviders(<Probe />);
      await at(14_999);
      expect(screen.getByTestId("loading")).toHaveTextContent("true");
      expect(server.presented()).toEqual(["C1"]);
      await at(15_000);
      await at(15_100);

      expect(screen.getByTestId("user")).toHaveTextContent(WORKER.email);
      expect(screen.getByTestId("loading")).toHaveTextContent("false");
      expect(server.presented()).toEqual(["C1"]);
      expect(server.state.alarms).toBe(0);
      expect(endOfflineShift).not.toHaveBeenCalled();
      expect(replaceMock).not.toHaveBeenCalledWith("/worker/login");
    },
  );

  it.each([
    ["6 s into a refresh answered at 15 s", 6_000, { kind: "after", ms: 15_000 } as Delivery],
    ["1 s into a refresh answered at 18 s", 1_000, { kind: "after", ms: 18_000 } as Delivery],
    ["1 s into a refresh whose answer is lost", 1_000, { kind: "lost" } as Delivery],
  ])(
    "End shift %s reaches the server and leaves no sign-out pending",
    async (_label, endShiftAt, delivery) => {
      const server = farmApi({ graceMs: 30_000 });
      vi.stubGlobal("fetch", server.fetch);
      renderWithProviders(<Probe />);
      await at(100);
      expect(screen.getByTestId("user")).toHaveTextContent(WORKER.email);

      // The board's next read finds the access token expired: a refresh
      // goes out on the slow link (here asked for directly).
      server.refreshPlan.push(delivery);
      const before = Date.now() - START.getTime();
      void refreshSessionDetailed();
      await at(before + endShiftAt);
      fireEvent.click(screen.getByText("end-shift"));
      await at(before + 60_000);

      expect(screen.getByTestId("user")).toHaveTextContent("none");
      expect(server.state.sent.map((entry) => entry.path)).toContain("/api/auth/logout");
      expect(server.state.revoked).toBe(true);
      // The sign-out was answered: nothing is left for "when the tablet is
      // back online" (worker.endShift.pendingRevocation).
      expect(readPendingRevocation()).toBeNull();
      expect(server.state.alarms).toBe(0);
    },
  );
});
