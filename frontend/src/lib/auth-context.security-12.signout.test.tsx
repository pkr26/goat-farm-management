/**
 * security-12 repair through the real AuthProvider: a manager's Sign out on
 * the desktop while a slow sign-in renewal holds the auth-cookie lock.
 *
 * Before the repair the sign-out's 15 s ran from the click, so behind a
 * renewal that holds the lock for 18-20 s it was never sent: the server kept
 * the manager's session and the sign-out stayed owed. Now its 15 s start once
 * it holds the lock: it goes out when the renewal lets go, presenting the
 * rotated cookie if it landed and the consumed one if not (the server ends
 * the whole session from either). A second click shares the first sign-out.
 *
 * The stubbed fetch is a small model of the API and of the browser's cookie
 * jar; AbortSignal.timeout runs on the faked clock.
 */

import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { refreshSessionDetailed, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import {
  clearPendingRevocation,
  pendingRevocationNoticeVisible,
  readPendingRevocation,
} from "@/lib/pending-revocation";
import { renderWithProviders } from "@/test/render";

const { replaceMock } = vi.hoisted(() => ({ replaceMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const START = new Date("2026-12-17T06:00:00.000Z");
const MANAGER = { id: 3, email: "manager@farm.test", name: "Manager" };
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
  return jwt({ sub: String(MANAGER.id), cookie });
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Delivery = { kind: "prompt" } | { kind: "after"; ms: number } | { kind: "lost" };

/** The API and the browser's cookie jar: family C, rotated on each refresh
 *  the server hears; a logout revokes the family it is shown. */
function farmApi() {
  const state = {
    jar: "C1" as string | null,
    revoked: false,
    sent: [] as Array<{ path: string; at: number; cookie: string | null }>,
  };
  let serial = 1;
  const minted = new Set<string>();
  const refreshPlan: Delivery[] = [];

  const fetchStub = vi.fn((input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = String(input);
    const signal = init?.signal ?? null;
    // A request whose signal is already aborted never leaves the browser.
    if (signal?.aborted) {
      return Promise.reject(
        signal.reason ?? new DOMException("The operation was aborted.", "AbortError"),
      );
    }
    const cookie = init?.credentials === "omit" ? null : state.jar;
    state.sent.push({ path, at: Date.now() - START.getTime(), cookie });
    if (path === "/api/auth/refresh") {
      const delivery = refreshPlan.shift() ?? { kind: "prompt" };
      const next = cookie === null || state.revoked ? null : `C${(serial += 1)}`;
      if (next !== null) minted.add(accessFor(next));
      return new Promise<Response>((resolve, reject) => {
        let done = false;
        const arrive = () => {
          if (done) return;
          done = true;
          if (next === null) {
            resolve(json(401, { detail: "Invalid or expired refresh token" }));
            return;
          }
          state.jar = next;
          resolve(json(200, { access_token: accessFor(next), token_type: "bearer", user: MANAGER }));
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

  return { fetch: fetchStub, state, refreshPlan };
}

function Probe() {
  const auth = useAuth();
  return (
    <div>
      <span data-testid="user">{auth.user ? auth.user.email : "none"}</span>
      <button onClick={() => void auth.signOut()}>sign-out</button>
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

describe("a manager's Sign out during a slow renewal (security-12 repair)", () => {
  // T27
  it.each([
    ["answered at 18 s", { kind: "after", ms: 18_000 } as Delivery, 18_000, "C3"],
    ["whose answer is lost", { kind: "lost" } as Delivery, 20_000, "C2"],
  ])(
    "Sign out 1 s into a renewal %s, clicked twice, signs out at once and reaches the server once",
    async (_label, delivery, sentAt, cookie) => {
      const server = farmApi();
      vi.stubGlobal("fetch", server.fetch);
      renderWithProviders(<Probe />);
      await at(100);
      expect(screen.getByTestId("user")).toHaveTextContent(MANAGER.email);
      expect(server.state.jar).toBe("C2");

      // The page's next read finds the access token expired: the renewal
      // goes out on the slow link (asked for directly here).
      server.refreshPlan.push(delivery);
      const before = Date.now() - START.getTime();
      void refreshSessionDetailed();
      await at(before + 1_000);
      fireEvent.click(screen.getByText("sign-out"));
      expect(screen.getByTestId("user")).toHaveTextContent("none");
      expect(replaceMock).toHaveBeenCalledWith("/login");
      await at(before + 1_500);
      fireEvent.click(screen.getByText("sign-out"));

      for (const checkpoint of [2_000, 10_000, 17_000, 19_000, 21_000, 40_000]) {
        await at(before + checkpoint);
        // The sign-out is queued or answered: never 'pending until online'.
        expect(pendingRevocationNoticeVisible(), `the notice at ${checkpoint} ms`).toBe(false);
      }
      await at(before + 60_000);
      const logouts = server.state.sent.filter((entry) => entry.path === "/api/auth/logout");
      expect(logouts).toEqual([{ path: "/api/auth/logout", at: before + sentAt, cookie }]);
      expect(screen.getByTestId("user")).toHaveTextContent("none");
      expect(server.state.revoked).toBe(true);
      expect(readPendingRevocation()).toBeNull();
    },
  );
});
