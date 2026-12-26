/**
 * security-11 on the shed tablet: the farm list could not be read right after
 * a PIN sign-in, a reload or a manager's sign-in (patchy 4G, the server
 * restarting). The session is kept and the tablet says the farm did not load,
 * with Retry, instead of signing the worker out (which also deleted the
 * offline duty list) or sending the board back to the PIN pad.
 *
 * End to end through the real AuthProvider, the worker shell and its pages.
 */

import { IDBFactory } from "fake-indexeddb";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { clearWorkerOutboxBackoff } from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";
import WorkerLoginPage from "./login/page";
import WorkerBoardPage from "./page";

const { replace, router, navState, toastSuccess } = vi.hoisted(() => {
  const replace = vi.fn();
  // One router object for every render, as Next's useRouter gives: the PIN
  // door's unmount cleanup re-runs whenever signOut changes identity.
  return {
    replace,
    router: { replace, push: vi.fn(), prefetch: vi.fn() },
    navState: { pathname: "/worker" },
    toastSuccess: vi.fn(),
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: toastSuccess, error: vi.fn(), info: vi.fn(), warning: vi.fn(), getToasts: () => [], dismiss: vi.fn() },
}));

const RAVI = {
  access_token: "ravi-grant",
  token_type: "bearer",
  user: { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false },
};
const MANAGER = {
  access_token: "manager-grant",
  token_type: "bearer",
  user: { id: 1, email: "owner@farm.in", name: "Owner", must_change_password: false },
};
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];

const TITLE = "The farm did not load";
const DESCRIPTION =
  "You are still signed in. Check the signal and tap Retry. If someone else needs the tablet, tap End shift.";
const UNKNOWN_TITLE = "End shift?";
const UNKNOWN =
  "This tablet could not check its saved duties. Ending the shift will not delete any duties saved on this tablet.";

const duty: TaskOut = {
  id: 41, title: "Clean the kidding pen", title_key: null, title_args: {}, due_date: "2026-12-17",
  status: "PENDING", category: "OTHER", auto_generated: false, action_url: null,
  animal_id: null, purchase_batch_id: null, breeding_record_id: null,
  assigned_role_id: null, assigned_user_id: 9, recur_days: null, recurring_series_id: null,
  completed_by_id: null, completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
  created_at: "2026-12-17T00:00:00Z", created_by_id: null,
};
const BOARD: TaskTabsOut = {
  today: [duty], overdue: [], upcoming: [], awaiting: [], completed: [],
  today_total: 1, overdue_total: 0, upcoming_total: 0, awaiting_total: 0, completed_total: 0,
  today_offset: 0, overdue_offset: 0, upcoming_offset: 0, awaiting_offset: 0,
  active_limit: 200, completed_limit: 200, completed_offset: 0,
};

function SessionProbe() {
  const { user, farmsError } = useAuth();
  return <span data-testid="session-user">{`${user?.email ?? "signed out"}|${farmsError ?? "none"}`}</span>;
}

let calls: { farms: number; logout: number; logoutSession: number; tasks: number };
/** How many farm-list reads fail (503) before the list answers. */
let farmFailures: number;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem("herdly.tabletFarm", "3");
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  vi.stubGlobal("indexedDB", new IDBFactory());
  clearWorkerOutboxBackoff();
  replace.mockClear();
  toastSuccess.mockClear();
  navState.pathname = "/worker";
  calls = { farms: 0, logout: 0, logoutSession: 0, tasks: 0 };
  farmFailures = 2;
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json(RAVI)),
    http.get("/api/auth/farms", () => {
      calls.farms += 1;
      return calls.farms <= farmFailures
        ? HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 })
        : HttpResponse.json(FARMS);
    }),
    http.post("/api/auth/logout", () => {
      calls.logout += 1;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/auth/logout-session", () => {
      calls.logoutSession += 1;
      return new HttpResponse(null, { status: 204 });
    }),
    http.get("/api/tasks", () => {
      calls.tasks += 1;
      return HttpResponse.json(BOARD);
    }),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({ items: [{ membership_id: 11, display_name: "Ravi" }], next_after_membership_id: null }),
    ),
    http.post("/api/auth/worker-login", () => HttpResponse.json(RAVI)),
    http.post("/api/auth/login", () => HttpResponse.json(MANAGER)),
  );
});

function renderBoard() {
  navState.pathname = "/worker";
  return renderWithProviders(
    <LanguageProvider>
      <SessionProbe />
      <WorkerShell><WorkerBoardPage /></WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

function renderPinDoor() {
  navState.pathname = "/worker/login";
  return renderWithProviders(
    <LanguageProvider>
      <SessionProbe />
      <WorkerShell><WorkerLoginPage /></WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function findPanel(testId = "worker-farms-unavailable"): Promise<HTMLElement> {
  return await screen.findByTestId(testId, {}, { timeout: 5000 });
}

describe("the duty board when the farm did not load (security-11)", () => {
  it("Ravi stays signed in: the board says the farm did not load, with Retry, and nothing is revoked", async () => {
    renderBoard();

    const panel = await findPanel();
    const alert = within(panel).getByRole("alert");
    expect(alert).toHaveTextContent(TITLE);
    expect(alert).toHaveTextContent(DESCRIPTION);
    expect(within(panel).getByRole("button", { name: "Retry" })).toBeEnabled();
    expect(screen.getByTestId("worker-identity")).toHaveTextContent("Ravi");
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in|unavailable");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(replace).not.toHaveBeenCalledWith("/worker/login");
    expect(calls.logout + calls.logoutSession).toBe(0);
    expect(calls.tasks).toBe(0);
  });

  it("Retry loads the tablet's farm and its duties", async () => {
    const user = userEvent.setup();
    renderBoard();
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    expect(await screen.findByText(duty.title)).toBeInTheDocument();
    expect(screen.queryByTestId("worker-farms-unavailable")).not.toBeInTheDocument();
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in|none");
    expect(currentRequestScope()?.farmScope).toBe("3");
  });

  it("Retry opens the tablet's farm even when this browser had stored another one", async () => {
    // A farm from a manager's session on this browser is not in Ravi's list:
    // the reload's own choice would leave him with no farm. The tablet's
    // pinned farm is his, as after a PIN sign-in.
    localStorage.setItem("goatfarm.farmId", "7");
    const user = userEvent.setup();
    renderBoard();
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    expect(await screen.findByText(duty.title)).toBeInTheDocument();
    expect(currentRequestScope()?.farmScope).toBe("3");
    expect(replace).not.toHaveBeenCalledWith("/worker/login");
  });

  it("a Retry that fails again keeps the panel and the session", async () => {
    farmFailures = 3;
    const user = userEvent.setup();
    renderBoard();
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(calls.farms).toBe(3));
    await waitFor(() =>
      expect(within(screen.getByTestId("worker-farms-unavailable")).getByRole("button", { name: "Retry" })).toBeEnabled(),
    );
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in|unavailable");
    expect(calls.logout + calls.logoutSession).toBe(0);
  });

  it("End shift asks the 'could not check' question: Cancel keeps Ravi, confirming signs him out", async () => {
    const user = userEvent.setup();
    renderBoard();
    await findPanel();

    await user.click(screen.getByTestId("end-shift"));
    let dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    expect(dialog).toHaveTextContent(UNKNOWN);
    await user.click(within(dialog).getByTestId("end-shift-cancel"));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in");
    expect(calls.logout).toBe(0);

    await user.click(screen.getByTestId("end-shift"));
    dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    await user.click(within(dialog).getByTestId("end-shift-confirm"));

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out|none"));
    expect(calls.logout).toBe(1);
    expect(replace).toHaveBeenCalledWith("/worker/login");
  });

  it("is in Telugu on a Telugu tablet", async () => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    renderBoard();
    const panel = await findPanel();
    await waitFor(() => expect(document.documentElement.lang).toBe("te"));

    const alert = within(panel).getByRole("alert");
    expect(alert).toHaveTextContent(te["worker.farmUnavailable.title"]!);
    expect(alert).toHaveTextContent(te["worker.farmUnavailable.description"]!);
    expect(within(panel).getByRole("button", { name: te["common.retry"]! })).toBeInTheDocument();
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
  });
});

describe("the PIN door when the farm list could not be read (security-11)", () => {
  function startSignedOut() {
    server.use(http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })));
  }

  it("a PIN sign-in keeps Ravi's session and goes on to the board", async () => {
    startSignedOut();
    const user = userEvent.setup();
    renderPinDoor();
    await user.click(await screen.findByRole("button", { name: "Ravi" }));
    for (const digit of "4321") await user.click(screen.getByTestId(`pin-key-${digit}`));
    await user.click(screen.getByTestId("pin-sign-in"));

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"), { timeout: 5000 });
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in|unavailable");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls.logout + calls.logoutSession).toBe(0);
  });

  it("the setup's farm choice offers Retry, not 'no farms to pin', and keeps the manager signed in", async () => {
    startSignedOut();
    localStorage.removeItem("herdly.tabletFarm");
    const user = userEvent.setup();
    renderPinDoor();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText("Email"), "owner@farm.in");
    await user.type(screen.getByLabelText("Password"), "owner-pass-123");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    const panel = await findPanel("worker-setup-farms-unavailable");
    expect(within(panel).getByRole("alert")).toHaveTextContent("Couldn't load your farms");
    expect(screen.queryByText("This account has no farms to pin.")).not.toBeInTheDocument();
    expect(calls.logout + calls.logoutSession).toBe(0);
    expect(screen.getByTestId("session-user")).toHaveTextContent("owner@farm.in|unavailable");

    await user.click(within(panel).getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("setup-farm-3")).toBeInTheDocument();
    expect(screen.queryByTestId("worker-setup-farms-unavailable")).not.toBeInTheDocument();
  });

  it("the manager link says the tablet could not be moved (check the signal), never that the manager is not allowed", async () => {
    startSignedOut();
    const user = userEvent.setup();
    renderPinDoor();
    await user.click(await screen.findByTestId("worker-manage-tablet"));
    await user.type(screen.getByLabelText("Email"), "owner@farm.in");
    await user.type(screen.getByLabelText("Password"), "owner-pass-123");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(
      await screen.findByText(
        "The tablet could not be taken off this farm — check the signal and try again. It stays on its farm.",
        {},
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Only the owner or a team manager of this tablet's farm can move it/)).not.toBeInTheDocument();
    expect(localStorage.getItem("herdly.tabletFarm")).toBe("3");
  });

  it("a reload of the PIN door with a live session whose farm did not load offers Retry and End shift", async () => {
    const user = userEvent.setup();
    renderPinDoor();

    const panel = await findPanel();
    expect(within(panel).getByRole("alert")).toHaveTextContent(TITLE);
    expect(screen.getByRole("heading", { name: "Ravi" })).toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster")).not.toBeInTheDocument();

    await user.click(within(panel).getByTestId("worker-farms-end-shift"));

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out|none"));
    expect(calls.logout).toBe(1);
    expect(await screen.findByTestId("worker-roster")).toBeInTheDocument();
  });

  it("Retry on the PIN door opens the board once the tablet's farm loads", async () => {
    const user = userEvent.setup();
    renderPinDoor();
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    expect(currentRequestScope()?.farmScope).toBe("3");
    expect(calls.logout + calls.logoutSession).toBe(0);
  });
});
