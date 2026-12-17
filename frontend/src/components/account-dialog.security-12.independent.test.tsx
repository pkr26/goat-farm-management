/**
 * security-12, independent verification (round 2): the Account dialog's
 * password change on a slow link, through the real dialog, the real
 * AuthProvider and the real API client.
 *
 * fe-session-transport-2 names this path too: a password change revokes every
 * other session and rotates this browser's refresh cookie into a new family
 * (Q1), and the dialog then pulls a fresh access token with a refresh that
 * presents Q1. Before security-12 that refresh was abandoned at 10 s: when
 * the server had already rotated Q1 into Q2, the browser dropped Q2, kept the
 * consumed Q1, and the next request (with the old, now refused bearer) made a
 * refresh that presented Q1 after the server's grace: the new session was
 * revoked as stolen and the manager signed out right after changing the
 * password. Now the dialog still says "Reconnecting" at 10 s, but the request
 * runs on under the cookie lock: Q2 lands, its token is installed into the
 * same session, and a request a minute later just works.
 *
 * fetch is stubbed with a small model of the API and the browser's cookie
 * jar (refresh rotates one-time cookies with a 30 s grace for an unused
 * successor; anything else revokes the family and raises the stolen-session
 * alarm). Like a browser, an aborted request's late answer is dropped.
 */

import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import en from "@/lib/i18n/en";
import { clearPendingRevocation } from "@/lib/pending-revocation";
import { toast } from "@/lib/toast";
import { renderWithProviders } from "@/test/render";

import { AccountDialog } from "./account-dialog";

const { replace } = vi.hoisted(() => ({ replace: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const MANAGER = { id: 4, email: "manager@farm.in", name: "Suresh", must_change_password: false };
const FARMS = [{ id: 1, name: "Nizamabad Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const GRACE_MS = 30_000;

type Delivery = { kind: "prompt" } | { kind: "after"; ms: number } | { kind: "lost" };

let model: {
  jar: string | null;
  serials: Map<string, number>;
  consumedAt: Map<string, number>;
  successorOf: Map<string, string>;
  revoked: Set<string>;
  alarms: number;
  t0: number;
  refreshPlan: Delivery[];
  sent: Array<{ route: string; at: number; authorization: string | null; cookie: string | null }>;
};

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mint(family: string): string {
  const serial = (model.serials.get(family) ?? 0) + 1;
  model.serials.set(family, serial);
  return `${family}${serial}`;
}

function rotate(cookie: string | null): string | null {
  if (cookie === null || model.revoked.has(cookie.charAt(0))) return null;
  const consumed = model.consumedAt.get(cookie);
  if (consumed === undefined) {
    model.consumedAt.set(cookie, Date.now());
    const next = mint(cookie.charAt(0));
    model.successorOf.set(cookie, next);
    return next;
  }
  const next = model.successorOf.get(cookie);
  if (next !== undefined && Date.now() - consumed <= GRACE_MS && !model.consumedAt.has(next)) {
    return next;
  }
  model.revoked.add(cookie.charAt(0));
  model.alarms += 1;
  return null;
}

/** A grant of a live family: the password change revokes family C, so its
 *  grants are refused from then on. */
function validBearer(authorization: string | null): boolean {
  const token = authorization?.replace(/^Bearer /, "") ?? null;
  return token !== null && token.endsWith(".grant") && !model.revoked.has(token.charAt(0));
}

function fakeApi(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const route = String(input).split("?", 1)[0];
  const signal = init?.signal ?? null;
  if (signal?.aborted) {
    return Promise.reject(signal.reason ?? new DOMException("The operation was aborted.", "AbortError"));
  }
  const cookie = init?.credentials === "omit" ? null : model.jar;
  const authorization = new Headers(init?.headers).get("Authorization");
  model.sent.push({ route, at: Date.now() - model.t0, authorization, cookie });
  if (route === "/api/auth/refresh") {
    const delivery = model.refreshPlan.shift() ?? { kind: "prompt" };
    const next = rotate(cookie);
    return new Promise<Response>((resolve, reject) => {
      let done = false;
      const arrive = () => {
        if (done) return;
        done = true;
        if (next === null) {
          resolve(json(401, { detail: "Invalid or expired refresh token" }));
          return;
        }
        model.jar = next;
        resolve(json(200, { access_token: `${next}.grant`, token_type: "bearer", user: MANAGER }));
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
      else if (delivery.kind === "prompt") arrive();
    });
  }
  if (!validBearer(authorization)) {
    return Promise.resolve(json(401, { detail: "Could not validate credentials" }));
  }
  if (route === "/api/auth/change-password") {
    // Every session of the account is revoked; this browser gets a new family.
    if (cookie !== null) model.revoked.add(cookie.charAt(0));
    const next = mint("Q");
    model.jar = next;
    return Promise.resolve(
      json(200, { access_token: `${next}.grant`, token_type: "bearer", user: MANAGER }),
    );
  }
  if (route === "/api/auth/farms") return Promise.resolve(json(200, FARMS));
  return Promise.resolve(json(200, MANAGER));
}

function SessionProbe() {
  const { user } = useAuth();
  return <span data-testid="session-user">{user?.email ?? "signed out"}</span>;
}

async function advanceTo(ms: number): Promise<void> {
  const now = Date.now() - model.t0;
  if (ms < now) throw new Error(`the timeline went backwards: ${ms} < ${now}`);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms - now);
  });
}

beforeEach(() => {
  setAccessToken(null);
  setCurrentFarmId(null);
  clearPendingRevocation();
  replace.mockClear();
  model = {
    jar: "C1",
    serials: new Map([["C", 1]]),
    consumedAt: new Map(),
    successorOf: new Map(),
    revoked: new Set(),
    alarms: 0,
    t0: Date.now(),
    refreshPlan: [],
    sent: [],
  };
  vi.stubGlobal("fetch", vi.fn(fakeApi));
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
  setAccessToken(null);
  setCurrentFarmId(null);
  clearPendingRevocation();
});

describe("a password change whose follow-up refresh is slow (security-12, round 2)", () => {
  it("says 'Reconnecting' at 10 s, installs the late Q2 at 15 s, and a request a minute later needs no refresh at all", async () => {
    const success = vi.spyOn(toast, "success");
    renderWithProviders(
      <>
        <SessionProbe />
        <AccountDialog name={MANAGER.name} email={MANAGER.email} />
      </>,
    );
    await screen.findByText(MANAGER.email, undefined, { timeout: 4_000 });
    expect(model.jar).toBe("C2");

    fireEvent.click(screen.getByRole("button", { name: /^Account/ }));
    const dialog = await screen.findByRole("dialog", { name: en["account.title"] }, { timeout: 4_000 });
    fireEvent.change(within(dialog).getByLabelText("Current password for password change"), {
      target: { value: "old-password-1" },
    });
    fireEvent.change(within(dialog).getByLabelText("New password"), {
      target: { value: "new-password-123" },
    });
    fireEvent.change(within(dialog).getByLabelText("Confirm new password"), {
      target: { value: "new-password-123" },
    });

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    model.t0 = Date.now();
    model.sent = [];
    model.refreshPlan.push({ kind: "after", ms: 15_000 });
    fireEvent.click(within(dialog).getByRole("button", { name: "Change password" }));
    await advanceTo(0);
    expect(model.sent.map((entry) => [entry.route, entry.at, entry.cookie])).toEqual([
      ["/api/auth/change-password", 0, "C2"],
      ["/api/auth/refresh", 0, "Q1"],
    ]);

    await advanceTo(9_999);
    expect(success).not.toHaveBeenCalled();
    await advanceTo(10_000);
    // The caller's deadline: not the server's answer, so the session stays.
    expect(success).toHaveBeenCalledWith(en["account.password.toastReconnecting"]);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByTestId("session-user")).toHaveTextContent(MANAGER.email);

    await advanceTo(15_000);
    // The rotated cookie landed under the lock.
    expect(model.jar).toBe("Q2");

    // A minute later, long past the server's grace for the consumed Q1.
    await advanceTo(75_000);
    const me = apiFetch<{ id: number }>("/api/auth/me");
    await advanceTo(75_000);
    await expect(me).resolves.toMatchObject({ id: MANAGER.id });
    // The late answer's token was installed: no refresh was needed, and Q1
    // was never presented again.
    expect(model.sent.filter((entry) => entry.route === "/api/auth/refresh")).toHaveLength(1);
    expect(model.sent.at(-1)).toMatchObject({ route: "/api/auth/me", authorization: "Bearer Q2.grant" });
    expect(model.revoked).toEqual(new Set(["C"]));
    expect(model.alarms).toBe(0);
    expect(screen.getByTestId("session-user")).toHaveTextContent(MANAGER.email);
    expect(replace).not.toHaveBeenCalledWith("/login");
  });
});
