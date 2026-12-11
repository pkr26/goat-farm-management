/**
 * security-07 (fe-worker-offline-1): End shift with no signal must not leave
 * the worker signed in on the shared tablet.
 *
 * The audit's probe, end to end through the real AuthProvider, the worker
 * shell and the PIN pad: Ravi signs in, the tablet loses signal, he taps End
 * shift (the logout never reaches the server, so his httpOnly refresh cookie
 * survives), and next morning someone launches the tablet with signal.
 * Before the fix the launch refreshed that cookie and the PIN pad forwarded
 * straight to Ravi's board.
 */

import { IDBFactory } from "fake-indexeddb";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { clearWorkerOutboxBackoff } from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import WorkerLoginPage from "./login/page";
import { WorkerShell } from "./layout";

const { replace, navState } = vi.hoisted(() => ({
  replace: vi.fn(),
  navState: { pathname: "/worker" },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const MARKER = "herdly.pendingRevocation.v1";
const RAVI = { access_token: "ravi-grant", token_type: "bearer", user: { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false } };
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];

function SessionProbe() {
  const { user } = useAuth();
  return <span data-testid="session-user">{user?.email ?? "signed out"}</span>;
}

let calls: { refresh: number; logout: (string | null)[] };
let logoutAnswer: () => Response;

beforeEach(() => {
  localStorage.setItem("herdly.tabletFarm", "3");
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  vi.stubGlobal("indexedDB", new IDBFactory());
  clearWorkerOutboxBackoff();
  replace.mockClear();
  navState.pathname = "/worker";
  calls = { refresh: 0, logout: [] };
  logoutAnswer = () => HttpResponse.error() as Response;
  server.use(
    // Ravi's refresh cookie is valid server-side until something revokes it.
    http.post("/api/auth/refresh", () => {
      calls.refresh += 1;
      return HttpResponse.json(RAVI);
    }),
    http.post("/api/auth/logout", ({ request }) => {
      calls.logout.push(request.headers.get("Authorization"));
      return logoutAnswer();
    }),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({ items: [{ membership_id: 21, display_name: "Ravi" }], next_after_membership_id: null }),
    ),
  );
});

describe("End shift with no signal (security-07)", () => {
  it("shows the pending notice, and a relaunch with signal lands on the PIN pad, not the board", async () => {
    const user = userEvent.setup();
    const shift = renderWithProviders(
      <>
        <SessionProbe />
        <WorkerShell><p>duty board</p></WorkerShell>
      </>,
      createTestQueryClient(),
    );
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));
    expect(calls.refresh).toBe(1);

    // No signal in the shed: the logout fails at the transport.
    await user.click(await screen.findByTestId("end-shift"));
    await waitFor(() => expect(calls.logout).toEqual(["Bearer ravi-grant"]));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(replace).toHaveBeenCalledWith("/worker/login");
    expect(await screen.findByTestId("worker-pending-revocation")).toHaveTextContent(
      "Sign-out will finish when the tablet is back online.",
    );
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    shift.unmount();

    // Next morning: the PWA launches on the PIN pad with signal.
    replace.mockClear();
    navState.pathname = "/worker/login";
    logoutAnswer = () => new HttpResponse(null, { status: 204 });
    const relaunch = renderWithProviders(
      <>
        <SessionProbe />
        <WorkerShell><WorkerLoginPage /></WorkerShell>
      </>,
      createTestQueryClient(),
    );
    await relaunch.waitForAuthIdle();
    await screen.findByTestId("worker-roster");
    await waitFor(() => expect(calls.logout).toEqual(["Bearer ravi-grant", null]));
    await waitFor(() => expect(localStorage.getItem(MARKER)).toBeNull());
    await waitFor(() => expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument());
    await act(async () => {
      await settle();
    });
    // The cookie was revoked, never refreshed: nobody is signed in and the
    // PIN pad did not forward to Ravi's board.
    expect(calls.refresh).toBe(1);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
    expect(replace).not.toHaveBeenCalledWith("/worker");
    expect(screen.getByTestId("worker-roster")).toBeInTheDocument();
  });

  it("a relaunch while the server is still down stays on the PIN pad with the notice", async () => {
    localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.now(), id: "end-shift" }));
    navState.pathname = "/worker/login";
    logoutAnswer = () => HttpResponse.json({ detail: "Unavailable" }, { status: 503 });
    const relaunch = renderWithProviders(
      <>
        <SessionProbe />
        <WorkerShell><WorkerLoginPage /></WorkerShell>
      </>,
      createTestQueryClient(),
    );
    await relaunch.waitForAuthIdle();
    await screen.findByTestId("worker-roster");
    await waitFor(() => expect(calls.logout).toEqual([null]));
    expect(await screen.findByTestId("worker-pending-revocation")).toBeInTheDocument();
    await act(async () => {
      await settle();
    });
    expect(calls.refresh).toBe(0);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out");
    expect(replace).not.toHaveBeenCalledWith("/worker");
    expect(localStorage.getItem(MARKER)).not.toBeNull();
  });
});
