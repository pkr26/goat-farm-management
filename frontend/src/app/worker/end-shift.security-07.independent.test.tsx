/**
 * security-07 (fe-worker-offline-1), independent tester's cases.
 *
 * These drive the real AuthProvider, worker shell and PIN pad against a
 * small STATEFUL fake of the auth API: it keeps the browser's httpOnly
 * cookie jar and which refresh families are still live, and it answers
 * POST /api/auth/logout the way the backend does (a cookie-only logout
 * revokes the jar's family and deletes the cookie; a bearer that names a
 * different session than the jar's cookie gets 401 and nothing is revoked).
 * So each case can assert the thing that matters on a shared tablet: which
 * worker's session is still usable on the server afterwards.
 */

import { IDBFactory } from "fake-indexeddb";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { clearWorkerOutboxBackoff } from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import WorkerLoginPage from "./login/page";
import { WorkerShell } from "./layout";

const { replace, router, navState } = vi.hoisted(() => {
  const replace = vi.fn();
  // Next's router object is stable across renders; the setup flow's
  // abandonment cleanup depends on that.
  return { replace, router: { replace, push: vi.fn(), prefetch: vi.fn() }, navState: { pathname: "/worker" } };
});

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const MARKER = "herdly.pendingRevocation.v1";
const TABLET_FARM = "herdly.tabletFarm";
const PIN = "4321";
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const WORKERS: Record<number, { id: number; email: string; name: string; must_change_password: boolean }> = {
  21: { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false },
  22: { id: 10, email: "sita@farm.in", name: "Sita", must_change_password: false },
};
const MANAGER = { id: 2, email: "manager@farm.in", name: "Manager", must_change_password: false };
const EN_NOTICE = "Sign-out will finish when the tablet is back online.";
const TE_NOTICE = "టాబ్లెట్ మళ్లీ ఆన్‌లైన్ అయినప్పుడు సైన్ అవుట్ పూర్తవుతుంది.";

type LogoutMode = "network" | "503" | "captive" | "ok";

interface FakeAuthServer {
  /** The refresh family whose cookie sits in the tablet browser's jar. */
  jar: string | null;
  /** family id -> still usable on the server */
  live: Map<string, boolean>;
  owner: Map<string, number>;
  seq: number;
  log: string[];
  refreshes: number;
  logout: LogoutMode;
  /** Replace a worker-login answer (the race case streams its body). */
  workerLoginBody: ((family: string, token: string) => Response) | null;
  /** Round 2: the manager's account has an authenticator (TOTP). */
  managerTotp: boolean;
  /** Round 2: how GET /api/auth/farms answers, and an optional hold.
   * security-11: "403" is the server refusing the list; a "503" keeps the
   * session (signed in, farms unavailable). */
  farms: "ok" | "503" | "403";
  farmsGate: Promise<void> | null;
}

let api: FakeAuthServer;

function newFamily(name: string, userId: number): string {
  api.seq += 1;
  const family = `${name.toLowerCase()}-${api.seq}`;
  api.live.set(family, true);
  api.owner.set(family, userId);
  return family;
}

function liveFamilies(): string[] {
  return [...api.live.entries()].filter(([, live]) => live).map(([family]) => family);
}

function tokenOut(family: string, user: (typeof WORKERS)[number]) {
  return { access_token: `${family}.grant`, token_type: "bearer", user };
}

/** A challenge token shaped like the backend's (header.payload.signature,
 *  base64url without padding); only its payload matters to the tablet. */
function challengeJwt(claims: Record<string, unknown>): string {
  const payload = btoa(JSON.stringify(claims)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.${payload}.c2lnbmF0dXJl`;
}

function decodeClaims(token: string): Record<string, unknown> {
  const segment = token.split(".")[1] ?? "";
  const padded = segment.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(segment.length / 4) * 4, "=");
  return JSON.parse(atob(padded)) as Record<string, unknown>;
}

function bearerFamily(request: Request): string | null {
  const header = request.headers.get("Authorization");
  if (header === null) return null;
  return header.replace(/^Bearer /, "").split(".")[0] ?? null;
}

function installFakeAuthServer(): void {
  server.use(
    http.post("/api/auth/worker-login", async ({ request }) => {
      const body = (await request.json()) as { membership_id: number; pin: string };
      const worker = WORKERS[body.membership_id];
      if (worker === undefined || body.pin !== PIN) {
        api.log.push(`worker-login:${worker?.name ?? "?"}:401`);
        return HttpResponse.json({ detail: "Invalid PIN." }, { status: 401 });
      }
      const family = newFamily(worker.name, worker.id);
      // The Set-Cookie arrives with the response headers.
      api.jar = family;
      api.log.push(`worker-login:${worker.name}`);
      if (api.workerLoginBody !== null) return api.workerLoginBody(family, `${family}.grant`);
      return HttpResponse.json(tokenOut(family, worker));
    }),
    http.post("/api/auth/refresh", () => {
      api.refreshes += 1;
      api.log.push("refresh");
      const family = api.jar;
      if (family === null || api.live.get(family) !== true) {
        return HttpResponse.json({ detail: "Invalid or expired refresh token" }, { status: 401 });
      }
      const user = Object.values(WORKERS).find((worker) => worker.id === api.owner.get(family));
      return HttpResponse.json(tokenOut(family, user ?? WORKERS[21]));
    }),
    http.post("/api/auth/logout", ({ request }) => {
      const bearer = bearerFamily(request);
      const kind = bearer === null ? "cookie-only" : "bearer";
      api.log.push(`logout:${kind}:${api.logout}`);
      if (api.logout === "network") return HttpResponse.error();
      if (api.logout === "503") return HttpResponse.json({ detail: "Unavailable" }, { status: 503 });
      if (api.logout === "captive") {
        return new HttpResponse("<html><body>Log in to the hotspot</body></html>", {
          status: 200,
          headers: { "Content-Type": "text/html" },
        });
      }
      if (api.jar !== null && bearer !== null && bearer !== "setup" && api.jar !== bearer) {
        return HttpResponse.json(
          { detail: "Refresh cookie and bearer token identify different accounts" },
          { status: 401 },
        );
      }
      const revoked = api.jar ?? bearer;
      if (revoked !== null && api.live.has(revoked)) {
        api.live.set(revoked, false);
        api.log.push(`revoked:${revoked}`);
      }
      api.jar = null;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/auth/logout-session", () => {
      api.log.push("logout-session");
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/auth/login", async ({ request }) => {
      const body = (await request.json()) as { tablet_setup?: boolean };
      // The tablet setup is cookie-free: the jar keeps whatever it held.
      api.log.push(body.tablet_setup ? "tablet-setup-login" : "login");
      if (api.managerTotp) {
        // Password accepted, second factor demanded: no cookie yet. The
        // challenge carries the setup flag, exactly as the backend's does.
        return HttpResponse.json({
          mfa_token: challengeJwt({ sub: String(MANAGER.id), typ: "mfa", tablet_setup: body.tablet_setup === true }),
        });
      }
      return HttpResponse.json({ access_token: "setup.grant", token_type: "bearer", user: MANAGER });
    }),
    http.post("/api/auth/totp/challenge", async ({ request }) => {
      const body = (await request.json()) as { mfa_token: string; code: string };
      const claims = decodeClaims(body.mfa_token);
      if (claims.tablet_setup === true) {
        // The setup's exchange is cookie-free too.
        api.log.push("totp:tablet-setup");
        return HttpResponse.json({ access_token: "setup.grant", token_type: "bearer", user: MANAGER });
      }
      const family = newFamily("Manager", MANAGER.id);
      api.jar = family;
      api.log.push("totp:Manager");
      return HttpResponse.json(tokenOut(family, MANAGER));
    }),
    http.get("/api/auth/farms", async () => {
      if (api.farmsGate !== null) {
        api.log.push("farms:held");
        await api.farmsGate;
      }
      if (api.farms === "503") {
        api.log.push("farms:503");
        return HttpResponse.json({ detail: "Unavailable" }, { status: 503 });
      }
      if (api.farms === "403") {
        api.log.push("farms:403");
        return HttpResponse.json({ detail: "Forbidden" }, { status: 403 });
      }
      return HttpResponse.json(FARMS);
    }),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({
        items: [
          { membership_id: 21, display_name: "Ravi" },
          { membership_id: 22, display_name: "Sita" },
        ],
        next_after_membership_id: null,
      }),
    ),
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
      <WorkerShell>{page}</WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

/** Ravi is signed in on the board with a live cookie in the jar. */
async function raviOnTheBoard() {
  const family = newFamily("Ravi", 9);
  api.jar = family;
  const view = launch(<p>duty board</p>, "/worker");
  await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));
  return { view, family };
}

/** An End shift from an earlier launch that never reached the server. */
function earlierOfflineEndShift(): string {
  const family = newFamily("Ravi", 9);
  api.jar = family;
  localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.UTC(2026, 11, 9, 18), id: "shed" }));
  return family;
}

async function enterPin(user: ReturnType<typeof userEvent.setup>, name: string, pin: string) {
  await user.click(await screen.findByRole("button", { name }));
  for (const digit of pin) await user.click(screen.getByTestId(`pin-key-${digit}`));
  await user.click(screen.getByTestId("pin-sign-in"));
}

async function quietly(ms = 50) {
  await act(async () => {
    await settle(ms);
  });
}

beforeEach(() => {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  vi.stubGlobal("indexedDB", new IDBFactory());
  clearWorkerOutboxBackoff();
  replace.mockClear();
  api = {
    jar: null,
    live: new Map(),
    owner: new Map(),
    seq: 0,
    log: [],
    refreshes: 0,
    logout: "ok",
    workerLoginBody: null,
    managerTotp: false,
    farms: "ok",
    farmsGate: null,
  };
  installFakeAuthServer();
});

describe("End shift with no signal, against a stateful auth server (security-07)", () => {
  it("the next worker's day: the relaunch kills Ravi's family on the server, and only Sita's session is live after she signs in", async () => {
    localStorage.setItem(TABLET_FARM, "3");
    const { view, family: ravi } = await raviOnTheBoard();
    const user = userEvent.setup();

    api.logout = "network";
    await user.click(await screen.findByTestId("end-shift"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(await screen.findByTestId("worker-pending-revocation")).toHaveTextContent(EN_NOTICE);
    // The server never heard: Ravi's cookie is still in the jar and live.
    expect(api.jar).toBe(ravi);
    expect(api.live.get(ravi)).toBe(true);
    view.unmount();

    // Next morning, with signal, the PWA opens on the PIN pad.
    api.logout = "ok";
    replace.mockClear();
    const relaunch = launch(<WorkerLoginPage />, "/worker/login");
    await relaunch.waitForAuthIdle();
    await waitFor(() => expect(api.live.get(ravi)).toBe(false));
    await waitFor(() => expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument());
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(api.jar).toBeNull();
    await quietly();
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
    expect(replace).not.toHaveBeenCalledWith("/worker");
    // The launch never presented Ravi's cookie to /refresh.
    expect(api.refreshes).toBe(1);

    await enterPin(user, "Sita", PIN);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("sita@farm.in"));
    expect(liveFamilies()).toEqual([api.jar]);
    expect(api.jar).toMatch(/^sita-/);
    expect(api.log).toEqual([
      "refresh",
      "logout:bearer:network",
      "logout:cookie-only:ok",
      `revoked:${ravi}`,
      "worker-login:Sita",
    ]);

    // Nothing stale is left behind: Sita's own relaunch later in her shift
    // restores her session as before, with no revocation sent.
    relaunch.unmount();
    setAccessToken(null);
    const sitaRelaunch = launch(<p>duty board</p>, "/worker");
    await sitaRelaunch.waitForAuthIdle();
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("sita@farm.in"));
    expect(api.log.slice(5)).toEqual(["refresh"]);
    expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument();
  });

  it("an End shift the server answers ends Ravi's family at once, shows no notice and leaves nothing for the next launch to do", async () => {
    localStorage.setItem(TABLET_FARM, "3");
    const { view, family: ravi } = await raviOnTheBoard();
    const user = userEvent.setup();

    await user.click(await screen.findByTestId("end-shift"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    await waitFor(() => expect(api.live.get(ravi)).toBe(false));
    await quietly();
    expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument();
    expect(localStorage.getItem(MARKER)).toBeNull();
    view.unmount();

    // The next launch behaves exactly as before the fix: one refresh, which
    // the server refuses (no cookie), and no revocation is sent.
    const relaunch = launch(<WorkerLoginPage />, "/worker/login");
    await relaunch.waitForAuthIdle();
    await quietly();
    expect(api.log).toEqual(["refresh", "logout:bearer:ok", `revoked:${ravi}`, "refresh"]);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
    expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument();
  });

  it("finishes in the same launch when signal returns ('online'), shown in Telugu until then", async () => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    localStorage.setItem(TABLET_FARM, "3");
    const { family: ravi } = await raviOnTheBoard();
    const user = userEvent.setup();

    api.logout = "network";
    await user.click(await screen.findByTestId("end-shift"));
    // The worker surface is Telugu-first: the notice is in Telugu.
    expect(await screen.findByTestId("worker-pending-revocation")).toHaveTextContent(TE_NOTICE);
    expect(api.live.get(ravi)).toBe(true);

    api.logout = "ok";
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    await waitFor(() => expect(api.live.get(ravi)).toBe(false));
    await waitFor(() => expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument());
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(api.refreshes).toBe(1);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
  });

  it("a hotspot login page answering End shift is not the server's answer: the cookie is revoked at the next launch instead of refreshed", async () => {
    localStorage.setItem(TABLET_FARM, "3");
    const { view, family: ravi } = await raviOnTheBoard();
    const user = userEvent.setup();

    api.logout = "captive";
    await user.click(await screen.findByTestId("end-shift"));
    expect(await screen.findByTestId("worker-pending-revocation")).toHaveTextContent(EN_NOTICE);
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    view.unmount();

    api.logout = "ok";
    const relaunch = launch(<WorkerLoginPage />, "/worker/login");
    await relaunch.waitForAuthIdle();
    await waitFor(() => expect(api.live.get(ravi)).toBe(false));
    await quietly();
    expect(api.refreshes).toBe(1);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
    expect(replace).not.toHaveBeenCalledWith("/worker");
  });

  it("a wrong PIN while the old sign-out is still failing keeps it pending; the right PIN finishes it first", async () => {
    localStorage.setItem(TABLET_FARM, "3");
    const ravi = earlierOfflineEndShift();
    api.logout = "503";
    const view = launch(<WorkerLoginPage />, "/worker/login");
    await view.waitForAuthIdle();
    await waitFor(() => expect(api.log).toContain("logout:cookie-only:503"));
    expect(await screen.findByTestId("worker-pending-revocation")).toBeInTheDocument();

    const user = userEvent.setup();
    await enterPin(user, "Sita", "1111");
    expect(await screen.findByText("Wrong PIN — try again.")).toBeInTheDocument();
    // A refused sign-in set no cookie: Ravi's is still the one in the jar,
    // still live, and still waiting to be revoked.
    expect(api.jar).toBe(ravi);
    expect(api.live.get(ravi)).toBe(true);
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    expect(await screen.findByTestId("worker-pending-revocation")).toBeInTheDocument();
    expect(api.refreshes).toBe(0);

    api.logout = "ok";
    // Still on Sita's PIN pad: type the right PIN.
    for (const digit of PIN) await user.click(screen.getByTestId(`pin-key-${digit}`));
    await user.click(screen.getByTestId("pin-sign-in"));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    expect(api.live.get(ravi)).toBe(false);
    expect(liveFamilies()).toEqual([api.jar]);
    expect(api.jar).toMatch(/^sita-/);
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(api.refreshes).toBe(0);
    const revokedAt = api.log.indexOf(`revoked:${ravi}`);
    expect(revokedAt).toBeGreaterThan(-1);
    expect(revokedAt).toBeLessThan(api.log.indexOf("worker-login:Sita"));
  });

  it("pinning the tablet (cookie-free setup) while Ravi's sign-out is pending leaves it pending, never refreshes, and 'online' finishes it", async () => {
    const ravi = earlierOfflineEndShift();
    api.logout = "503";
    const view = launch(<WorkerLoginPage />, "/worker/login");
    await view.waitForAuthIdle();
    await waitFor(() => expect(api.log).toContain("logout:cookie-only:503"));

    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText("Email"), "manager@farm.in");
    await user.type(screen.getByLabelText("Password"), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(await screen.findByTestId("setup-farm-3"));
    await waitFor(() => expect(api.log).toContain("logout-session"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(localStorage.getItem(TABLET_FARM)).toBe("3");

    // The setup set no cookie, so Ravi's cookie is still in the jar and
    // still owed a revocation; the PIN pad says so again.
    expect(api.jar).toBe(ravi);
    expect(api.live.get(ravi)).toBe(true);
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    expect(await screen.findByTestId("worker-pending-revocation")).toBeInTheDocument();
    expect(api.refreshes).toBe(0);

    api.logout = "ok";
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    await waitFor(() => expect(api.live.get(ravi)).toBe(false));
    await waitFor(() => expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument());
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(api.refreshes).toBe(0);
    expect(liveFamilies()).toEqual([]);
  });

  it.each([
    ["the tablet reconnects ('online')", () => window.dispatchEvent(new Event("online"))],
    ["the tablet is picked up again ('visibilitychange')", () => document.dispatchEvent(new Event("visibilitychange"))],
  ])("a retry that fires while Sita's sign-in answer is still arriving must not revoke Sita's new session: %s", async (_label, fireRetryEvent) => {
    localStorage.setItem(TABLET_FARM, "3");
    const ravi = earlierOfflineEndShift();
    // The server is flapping: the launch's and the PIN pad's revocations both
    // get a 503, but the PIN sign-in itself goes through.
    api.logout = "503";
    const view = launch(<WorkerLoginPage />, "/worker/login");
    await view.waitForAuthIdle();
    await waitFor(() => expect(api.log).toContain("logout:cookie-only:503"));

    let finishBody: (() => void) | null = null;
    api.workerLoginBody = (family, token) => {
      const encoder = new TextEncoder();
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          finishBody = () => {
            controller.enqueue(encoder.encode(JSON.stringify({ access_token: token, token_type: "bearer", user: WORKERS[22] })));
            controller.close();
          };
        },
      });
      expect(family).toMatch(/^sita-/);
      return new HttpResponse(stream, { status: 200, headers: { "Content-Type": "application/json" } });
    };

    const user = userEvent.setup();
    await enterPin(user, "Sita", PIN);
    await waitFor(() => expect(api.log).toContain("worker-login:Sita"));
    await waitFor(() => expect(finishBody).not.toBeNull());
    // Sita's Set-Cookie is in the jar (it came with the headers); the rest of
    // her answer is still on the wire, so the PIN pad has not signed her in.
    await quietly(20);
    const sita = api.jar;
    expect(sita).toMatch(/^sita-/);

    // The server has recovered, and the retry event fires at this moment.
    api.logout = "ok";
    act(() => {
      fireRetryEvent();
    });
    await quietly();
    act(() => {
      finishBody?.();
    });
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    await quietly();

    expect(screen.getByTestId("session-user")).toHaveTextContent("sita@farm.in");
    // The cookie in the jar is Sita's: revoking it now ends the session the
    // PIN pad has just opened (her board dies at the next refresh).
    expect(api.log).toEqual([
      "logout:cookie-only:503",
      "logout:cookie-only:503",
      "worker-login:Sita",
    ]);
    expect(api.live.get(sita ?? "")).toBe(true);
    expect(api.jar).toBe(sita);
    // Ravi's family was never reached: its cookie left the jar when Sita's
    // replaced it, and it idles out on the server after one shift.
    expect(api.live.get(ravi)).toBe(true);
  });
});

describe("End shift with no signal: verification round 2 (security-07)", () => {
  it("a manager with an authenticator pins the tablet while Ravi's sign-out still fails: the cookie-free code step keeps it owed, and 'online' finishes it", async () => {
    const ravi = earlierOfflineEndShift();
    api.logout = "503";
    api.managerTotp = true;
    const view = launch(<WorkerLoginPage />, "/worker/login");
    await view.waitForAuthIdle();
    await waitFor(() => expect(api.log).toContain("logout:cookie-only:503"));

    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText("Email"), "manager@farm.in");
    await user.type(screen.getByLabelText("Password"), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findByTestId("worker-setup-code");
    await user.type(screen.getByLabelText("Verification code"), "123456");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(await screen.findByTestId("setup-farm-3"));
    await waitFor(() => expect(api.log).toContain("logout-session"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(localStorage.getItem(TABLET_FARM)).toBe("3");
    expect(api.log).toContain("totp:tablet-setup");

    // Neither setup step set a cookie: Ravi's is still the one in the jar,
    // still live on the server, and still owed its revocation. The tablet
    // must neither forget that debt nor refresh his cookie.
    expect(api.jar).toBe(ravi);
    expect(api.live.get(ravi)).toBe(true);
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    expect(await screen.findByTestId("worker-pending-revocation")).toHaveTextContent(EN_NOTICE);
    expect(api.refreshes).toBe(0);

    api.logout = "ok";
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    await waitFor(() => expect(api.live.get(ravi)).toBe(false));
    await waitFor(() => expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument());
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(api.refreshes).toBe(0);
    expect(liveFamilies()).toEqual([]);
  });

  it("a retry that fires while Sita's sign-in is still loading her farms leaves her new session alone", async () => {
    localStorage.setItem(TABLET_FARM, "3");
    const ravi = earlierOfflineEndShift();
    api.logout = "503";
    const view = launch(<WorkerLoginPage />, "/worker/login");
    await view.waitForAuthIdle();
    await waitFor(() => expect(api.log).toContain("logout:cookie-only:503"));

    let releaseFarms!: () => void;
    api.farmsGate = new Promise<void>((resolve) => {
      releaseFarms = resolve;
    });
    const user = userEvent.setup();
    await enterPin(user, "Sita", PIN);
    await waitFor(() => expect(api.log).toContain("farms:held"));
    const sita = api.jar;
    expect(sita).toMatch(/^sita-/);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");

    // The server has recovered, and both retry triggers fire now.
    api.logout = "ok";
    act(() => {
      window.dispatchEvent(new Event("online"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await quietly();
    api.farmsGate = null;
    act(() => {
      releaseFarms();
    });
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    await quietly();

    expect(screen.getByTestId("session-user")).toHaveTextContent("sita@farm.in");
    expect(api.log).toEqual([
      "logout:cookie-only:503",
      "logout:cookie-only:503",
      "worker-login:Sita",
      "farms:held",
    ]);
    expect(api.jar).toBe(sita);
    expect(api.live.get(sita ?? "")).toBe(true);
    expect(api.live.get(ravi)).toBe(true);
    expect(localStorage.getItem(MARKER)).toBeNull();
  });

  it("a PIN sign-in that failed after its cookie landed is never restored silently: the relaunch revokes that cookie instead of refreshing it", async () => {
    localStorage.setItem(TABLET_FARM, "3");
    earlierOfflineEndShift();
    // A flapping server: revocations fail and the farm list is refused, while
    // the PIN sign-in itself goes through and sets Sita's cookie. security-11:
    // a farm list that merely fails (503) keeps the session instead, so the
    // sign-in only fails, and is revoked, on the server's refusal (403).
    api.logout = "503";
    api.farms = "403";
    const view = launch(<WorkerLoginPage />, "/worker/login");
    await view.waitForAuthIdle();
    await waitFor(() => expect(api.log).toContain("logout:cookie-only:503"));

    const user = userEvent.setup();
    await enterPin(user, "Sita", PIN);
    // The establishment gives up after its one retry and tries to revoke the
    // grant it was handed; that revocation fails too.
    await waitFor(() => expect(api.log).toContain("logout:bearer:503"));
    const sita = api.jar;
    expect(sita).toMatch(/^sita-/);
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    await quietly();
    expect(replace).not.toHaveBeenCalledWith("/worker");
    expect(api.live.get(sita ?? "")).toBe(true);
    const owed = JSON.parse(localStorage.getItem(MARKER) ?? "null") as { userId?: unknown } | null;
    expect(owed?.userId).toBe(WORKERS[22].id);
    view.unmount();

    // The next launch has a healthy server. Sita never got onto the board,
    // so the board must not open as Sita now.
    api.logout = "ok";
    api.farms = "ok";
    setAccessToken(null);
    replace.mockClear();
    const relaunch = launch(<WorkerLoginPage />, "/worker/login");
    await relaunch.waitForAuthIdle();
    await waitFor(() => expect(api.live.get(sita ?? "")).toBe(false));
    await quietly();
    expect(api.refreshes).toBe(0);
    expect(api.jar).toBeNull();
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
    expect(replace).not.toHaveBeenCalledWith("/worker");
  });
});
