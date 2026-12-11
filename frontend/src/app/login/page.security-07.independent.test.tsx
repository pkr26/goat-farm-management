/**
 * security-07 (fe-worker-offline-1), independent tester's cases, round 2.
 *
 * The farm's tablet is also a browser: the owner can open the manager's
 * /login (or /register) on it while a worker's End shift is still owed to
 * the server. These drive the real AuthProvider and the real forms against
 * a small STATEFUL fake of the auth API that keeps the browser's httpOnly
 * cookie jar and which refresh families are still live, so each case can
 * assert what matters: whose session is still usable on the server.
 *
 * The cookie-issuing answers here are the manager's TOTP exchange (whose
 * challenge says tablet_setup: false) and a registration. A retry that
 * fires while such an answer is still arriving must not revoke the session
 * it is opening, and a login answered with a TOTP challenge (no cookie yet)
 * must keep the debt, so a retry between the two steps finishes it.
 */

import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import LoginPage from "./page";
import RegisterPage from "../register/page";

const { replace, push, navState } = vi.hoisted(() => ({
  replace: vi.fn(),
  push: vi.fn(),
  navState: { pathname: "/login" },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push, prefetch: vi.fn() }),
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const MARKER = "herdly.pendingRevocation.v1";
const MANAGER = { id: 2, email: "manager@farm.in", name: "Manager", must_change_password: false };
const NEW_OWNER = { id: 30, email: "owner2@farm.in", name: null, must_change_password: false };

type LogoutMode = "503" | "ok";

interface FakeAuthServer {
  jar: string | null;
  live: Map<string, boolean>;
  seq: number;
  log: string[];
  refreshes: number;
  logout: LogoutMode;
  /** Replace a cookie-issuing answer (the race cases stream its body). */
  streamedAnswer: ((body: unknown) => Response) | null;
}

let api: FakeAuthServer;

function newFamily(name: string): string {
  api.seq += 1;
  const family = `${name.toLowerCase()}-${api.seq}`;
  api.live.set(family, true);
  return family;
}

function challengeJwt(claims: Record<string, unknown>): string {
  const payload = btoa(JSON.stringify(claims)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.${payload}.c2lnbmF0dXJl`;
}

function decodeClaims(token: string): Record<string, unknown> {
  const segment = token.split(".")[1] ?? "";
  const padded = segment.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(segment.length / 4) * 4, "=");
  return JSON.parse(atob(padded)) as Record<string, unknown>;
}

/** A JSON answer whose headers (and Set-Cookie) arrive at once while its
 *  body stays on the wire until `finish` is called. */
function streamed(body: unknown): { response: Response; finish: () => void } {
  let finish: () => void = () => {};
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      finish = () => {
        controller.enqueue(encoder.encode(JSON.stringify(body)));
        controller.close();
      };
    },
  });
  return {
    response: new HttpResponse(stream, { status: 200, headers: { "Content-Type": "application/json" } }),
    finish: () => finish(),
  };
}

function answer(body: unknown, status = 200): Response {
  return api.streamedAnswer !== null ? api.streamedAnswer(body) : HttpResponse.json(body as object, { status });
}

function installFakeAuthServer(): void {
  server.use(
    http.post("/api/auth/refresh", () => {
      api.refreshes += 1;
      api.log.push("refresh");
      return HttpResponse.json({ detail: "Invalid or expired refresh token" }, { status: 401 });
    }),
    http.post("/api/auth/logout", ({ request }) => {
      const kind = request.headers.get("Authorization") === null ? "cookie-only" : "bearer";
      api.log.push(`logout:${kind}:${api.logout}`);
      if (api.logout === "503") return HttpResponse.json({ detail: "Unavailable" }, { status: 503 });
      const revoked = api.jar;
      if (revoked !== null && api.live.get(revoked) === true) {
        api.live.set(revoked, false);
        api.log.push(`revoked:${revoked}`);
      }
      api.jar = null;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/auth/login", async ({ request }) => {
      const body = (await request.json()) as { tablet_setup?: boolean };
      api.log.push("login");
      // The manager's account has an authenticator: no cookie on this step.
      return HttpResponse.json({
        mfa_token: challengeJwt({ sub: String(MANAGER.id), typ: "mfa", tablet_setup: body.tablet_setup === true }),
      });
    }),
    http.post("/api/auth/totp/challenge", async ({ request }) => {
      const body = (await request.json()) as { mfa_token: string };
      expect(decodeClaims(body.mfa_token).tablet_setup).toBe(false);
      const family = newFamily("Manager");
      // The Set-Cookie arrives with the response headers.
      api.jar = family;
      api.log.push(`totp:${family}`);
      return answer({ access_token: `${family}.grant`, token_type: "bearer", user: MANAGER });
    }),
    http.post("/api/auth/register", () => {
      const family = newFamily("Owner2");
      api.jar = family;
      api.log.push(`register:${family}`);
      return answer({ access_token: `${family}.grant`, token_type: "bearer", user: NEW_OWNER }, 201);
    }),
    // A fresh account and this manager on a new device: no farm chosen yet,
    // so the form goes to /farm-select without a permissions read.
    http.get("/api/auth/farms", () => HttpResponse.json([])),
  );
}

function SessionProbe() {
  const { user } = useAuth();
  return <span data-testid="session-user">{user?.email ?? "signed out"}</span>;
}

function launch(page: ReactElement, pathname: string) {
  navState.pathname = pathname;
  return renderWithProviders(
    <LanguageProvider>
      <SessionProbe />
      {page}
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

/** Ravi's End shift from the tablet's board never reached the server. */
function earlierOfflineEndShift(): string {
  const family = newFamily("Ravi");
  api.jar = family;
  localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.UTC(2026, 11, 9, 18), id: "shed" }));
  return family;
}

async function quietly(ms = 50) {
  await act(async () => {
    await settle(ms);
  });
}

async function launchOwingRavi(page: ReactElement, pathname: string) {
  const ravi = earlierOfflineEndShift();
  const view = launch(page, pathname);
  await view.waitForAuthIdle();
  await waitFor(() => expect(api.log).toContain("logout:cookie-only:503"));
  return { view, ravi };
}

async function passwordStep(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText("Email"), MANAGER.email);
  await user.type(screen.getByLabelText("Password"), "manager-password-1234");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByLabelText("Authenticator code");
}

beforeEach(() => {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  replace.mockClear();
  push.mockClear();
  api = { jar: null, live: new Map(), seq: 0, log: [], refreshes: 0, logout: "503", streamedAnswer: null };
  installFakeAuthServer();
});

describe("the manager's forms on a tablet that still owes an End shift (security-07, round 2)", () => {
  it("a TOTP challenge sets no cookie, so a retry between the two steps still revokes Ravi; the code step then opens the manager's session", async () => {
    const { ravi } = await launchOwingRavi(<LoginPage />, "/login");
    const user = userEvent.setup();
    await passwordStep(user);

    // The password step was answered with a challenge only: Ravi's cookie is
    // still the one in the jar and is still owed its revocation.
    expect(api.jar).toBe(ravi);
    expect(localStorage.getItem(MARKER)).not.toBeNull();

    // The connection comes back while the manager fetches the phone.
    api.logout = "ok";
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    await waitFor(() => expect(api.live.get(ravi)).toBe(false));
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(api.jar).toBeNull();

    await user.type(screen.getByLabelText("Authenticator code"), "123456");
    await user.click(screen.getByRole("button", { name: "Verify code" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/farm-select"));
    await quietly();
    expect(screen.getByTestId("session-user")).toHaveTextContent(MANAGER.email);
    const manager = api.jar;
    expect(manager).toMatch(/^manager-/);
    expect(api.live.get(manager ?? "")).toBe(true);
    expect(api.refreshes).toBe(0);
    expect(api.log).toEqual([
      "logout:cookie-only:503",
      "logout:cookie-only:503",
      "login",
      "logout:cookie-only:ok",
      `revoked:${ravi}`,
      `totp:${manager}`,
    ]);
  });

  it.each([
    ["the tablet reconnects ('online')", () => window.dispatchEvent(new Event("online"))],
    ["the tablet is picked up again ('visibilitychange')", () => document.dispatchEvent(new Event("visibilitychange"))],
  ])("a retry while the manager's TOTP answer is still arriving must not revoke the manager's new session: %s", async (_label, fireRetryEvent) => {
    const { ravi } = await launchOwingRavi(<LoginPage />, "/login");
    const user = userEvent.setup();
    await passwordStep(user);

    let finishBody: (() => void) | null = null;
    api.streamedAnswer = (body) => {
      const { response, finish } = streamed(body);
      finishBody = finish;
      return response;
    };
    await user.type(screen.getByLabelText("Authenticator code"), "123456");
    await user.click(screen.getByRole("button", { name: "Verify code" }));
    await waitFor(() => expect(finishBody).not.toBeNull());
    await quietly(20);
    const manager = api.jar;
    expect(manager).toMatch(/^manager-/);

    api.logout = "ok";
    act(() => {
      fireRetryEvent();
    });
    await quietly();
    act(() => {
      finishBody?.();
    });
    await waitFor(() => expect(push).toHaveBeenCalledWith("/farm-select"));
    await quietly();

    expect(screen.getByTestId("session-user")).toHaveTextContent(MANAGER.email);
    expect(api.log).toEqual([
      "logout:cookie-only:503",
      "logout:cookie-only:503",
      "login",
      "logout:cookie-only:503",
      `totp:${manager}`,
    ]);
    expect(api.jar).toBe(manager);
    expect(api.live.get(manager ?? "")).toBe(true);
    // Ravi's cookie left the jar when the manager's replaced it; nothing on
    // this tablet can present it any more.
    expect(api.live.get(ravi)).toBe(true);
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(api.refreshes).toBe(0);
  });

  it("a retry while a registration's answer is still arriving must not revoke the new owner's session", async () => {
    const { ravi } = await launchOwingRavi(<RegisterPage />, "/register");
    let finishBody: (() => void) | null = null;
    api.streamedAnswer = (body) => {
      const { response, finish } = streamed(body);
      finishBody = finish;
      return response;
    };
    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/email/i), NEW_OWNER.email);
    await user.type(screen.getByLabelText(/password/i), "owner-password-1234");
    await user.click(screen.getByRole("button", { name: /create account/i }));
    await waitFor(() => expect(finishBody).not.toBeNull());
    await quietly(20);
    const owner = api.jar;
    expect(owner).toMatch(/^owner2-/);

    api.logout = "ok";
    act(() => {
      window.dispatchEvent(new Event("online"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await quietly();
    act(() => {
      finishBody?.();
    });
    await waitFor(() => expect(push).toHaveBeenCalledWith("/farm-select"));
    await quietly();

    expect(screen.getByTestId("session-user")).toHaveTextContent(NEW_OWNER.email);
    expect(api.log).toEqual(["logout:cookie-only:503", "logout:cookie-only:503", `register:${owner}`]);
    expect(api.jar).toBe(owner);
    expect(api.live.get(owner ?? "")).toBe(true);
    expect(api.live.get(ravi)).toBe(true);
    expect(localStorage.getItem(MARKER)).toBeNull();
  });
});
