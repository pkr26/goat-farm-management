/**
 * security-11 on the shed tablet, independent verification. Aimed at what the
 * implementer's tests leave out:
 *
 * - the finding's own tablet scenario: a reload of the OFFLINE page on flaky
 *   4G whose farm list fails must keep the saved shift (IndexedDB snapshot
 *   and marker), and a PIN sign-in whose farm list fails must keep the same
 *   worker's saved shift;
 * - End shift with no farm open signs out without deleting a saved duty;
 * - the setup's farm choice: Cancel revokes only the setup's own grant, a
 *   recovery-code setup keeps its grant (the spent code is not wasted) and
 *   Retry then pins the tablet;
 * - the manager link revokes only the manager's own grant and keeps the
 *   tablet's farm and saved names;
 * - Retry past a revoke tombstone, and the Telugu of the PIN door's panel and
 *   of the setup's farm choice.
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
import { TABLET_ROSTER_STORAGE_KEY } from "@/lib/tablet-roster-cache";
import { readOfflineShift } from "@/lib/worker-offline-shift";
import {
  clearWorkerOutboxBackoff,
  persistWorkerOperation,
  readWorkerOutbox,
  workerActionBody,
  writeWorkerSnapshot,
} from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import { WorkerShell } from "./layout";
import WorkerLoginPage from "./login/page";
import OfflineWorkerPage from "./offline/page";
import WorkerBoardPage from "./page";

const { replace, router, navState, toastSuccess, toastWarning } = vi.hoisted(() => {
  const replace = vi.fn();
  return {
    replace,
    router: { replace, push: vi.fn(), prefetch: vi.fn() },
    navState: { pathname: "/worker" },
    toastSuccess: vi.fn(),
    toastWarning: vi.fn(),
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: {
    success: toastSuccess, error: vi.fn(), info: vi.fn(), warning: toastWarning,
    getToasts: () => [], dismiss: vi.fn(),
  },
}));

const TABLET_FARM_KEY = "herdly.tabletFarm";
const RAVI = {
  access_token: "ravi-grant-2",
  token_type: "bearer",
  user: { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false },
};
const OWNER = {
  access_token: "owner-grant-2",
  token_type: "bearer",
  user: { id: 1, email: "owner@farm.in", name: "Owner", must_change_password: false },
};
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const UNKNOWN_TITLE = "End shift?";
const UNKNOWN =
  "This tablet could not check its saved duties. Ending the shift will not delete any duties saved on this tablet.";
const LONG = 15_000;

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

let calls: { farms: number; logout: number; logoutSession: number; tasks: number; challenge: number; enrol: number };
/** How many farm-list reads fail (503) before the list answers. */
let farmFailures: number;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem(TABLET_FARM_KEY, "3");
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  vi.stubGlobal("indexedDB", new IDBFactory());
  clearWorkerOutboxBackoff();
  replace.mockClear();
  toastSuccess.mockClear();
  toastWarning.mockClear();
  navState.pathname = "/worker";
  calls = { farms: 0, logout: 0, logoutSession: 0, tasks: 0, challenge: 0, enrol: 0 };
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
    http.post("/api/auth/login", () => HttpResponse.json(OWNER)),
    http.post("/api/team/tablets", () => {
      calls.enrol += 1;
      return HttpResponse.json({
        id: 70, farm_id: 3, label: null, created_at: "2026-12-17T03:00:00Z",
        created_by_name: "Owner", last_seen_at: null, this_device: true,
      });
    }),
  );
});

function startSignedOut() {
  server.use(http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })));
}

function renderAt(pathname: string, page: React.ReactElement) {
  navState.pathname = pathname;
  return renderWithProviders(
    <LanguageProvider>
      <SessionProbe />
      <WorkerShell>{page}</WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

/** Ravi's saved offline shift on farm 3: the IndexedDB snapshot and its
 * sessionStorage marker, as the board saves them. */
async function seedRavisOfflineShift(): Promise<void> {
  const now = Date.now();
  const expiresAt = now + 3_600_000;
  await writeWorkerSnapshot("9:3", {
    version: 1, actorScope: "9", farmScope: "3", workerName: "Ravi", farmName: "Tablet Farm",
    verifiedAt: now, expiresAt,
    tasks: [{ id: 41, title: "Clean the kidding pen", dueDate: "2026-12-17", canComplete: true, canSkip: true }],
  });
  sessionStorage.setItem("herdly:offline-shift:v1", JSON.stringify({ actorScope: "9", farmScope: "3", expiresAt }));
}

async function signInRaviByPin(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Ravi" }));
  for (const digit of "4321") await user.click(screen.getByTestId(`pin-key-${digit}`));
  await user.click(screen.getByTestId("pin-sign-in"));
}

describe("the saved offline shift on a flaky reload (fe-session-transport-1, tablet)", () => {
  it("a reload of the offline page whose farm list fails keeps the saved shift and the session", async () => {
    await seedRavisOfflineShift();
    renderAt("/worker/offline", <OfflineWorkerPage />);

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in|unavailable"), { timeout: 5000 });
    const shift = await readOfflineShift();
    expect(shift?.tasks.map((task) => task.title)).toEqual(["Clean the kidding pen"]);
    expect(sessionStorage.getItem("herdly:offline-shift:v1")).not.toBeNull();
    await settle(50);
    expect(calls.logout + calls.logoutSession).toBe(0);
    // Still signed in, so the offline page hands over to the board (which
    // says the farm did not load), never to the PIN pad.
    expect(replace).not.toHaveBeenCalledWith("/worker/login");
  }, LONG);

  it("a PIN sign-in whose farm list fails keeps the same worker's saved shift", async () => {
    startSignedOut();
    const user = userEvent.setup();
    const view = renderAt("/worker/login", <WorkerLoginPage />);
    await view.waitForAuthIdle();
    // Saved by an earlier session that went offline (a launch whose refresh
    // the server rejects ends the shift by design, so seed it after that).
    await seedRavisOfflineShift();

    await signInRaviByPin(user);

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"), { timeout: 5000 });
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in|unavailable");
    expect((await readOfflineShift())?.workerName).toBe("Ravi");
    await settle(50);
    expect(calls.logout + calls.logoutSession).toBe(0);
  }, LONG);
});

describe("End shift with no farm open (security-11)", () => {
  it("asks with the 'could not check' words; confirming signs out and keeps every saved duty", async () => {
    // A Done Ravi tapped earlier and could not send: End shift must leave it.
    const saved = await persistWorkerOperation(
      "/api/tasks/41/complete",
      workerActionBody("complete", new Date("2026-12-17T03:00:00Z")),
      { actorScope: "9", farmScope: "3" },
      { display: { title: duty.title, dueDate: duty.due_date } },
    );
    const user = userEvent.setup();
    renderAt("/worker", <WorkerBoardPage />);
    await screen.findByTestId("worker-farms-unavailable", {}, { timeout: 5000 });

    await user.click(screen.getByTestId("end-shift"));
    const dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    expect(dialog).toHaveTextContent(UNKNOWN);
    await user.click(within(dialog).getByTestId("end-shift-confirm"));

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out|none"));
    await waitFor(() => expect(calls.logout).toBe(1));
    const left = await readWorkerOutbox({ actorScope: "9", farmScope: "3" });
    expect(left.map((record) => [record.id, record.state])).toEqual([[saved.id, "pending"]]);
    expect(calls.tasks).toBe(0);
  }, LONG);
});

describe("the tablet setup's farm choice when the list does not load", () => {
  async function openSetupWithFarmsUnavailable(user: ReturnType<typeof userEvent.setup>) {
    startSignedOut();
    localStorage.removeItem(TABLET_FARM_KEY);
    renderAt("/worker/login", <WorkerLoginPage />);
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText("Email"), "owner@farm.in");
    await user.type(screen.getByLabelText("Password"), "owner-pass-123");
    await user.click(screen.getByRole("button", { name: "Continue" }));
  }

  it("Cancel revokes only the setup's own grant: the cookie logout is never sent and nothing is pinned", async () => {
    const user = userEvent.setup();
    await openSetupWithFarmsUnavailable(user);
    await screen.findByTestId("worker-setup-farms-unavailable", {}, { timeout: 5000 });
    expect(calls.logoutSession).toBe(0);

    await user.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out|none"));
    await waitFor(() => expect(calls.logoutSession).toBe(1));
    expect(calls.logout).toBe(0);
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
    expect(calls.enrol).toBe(0);
    expect(await screen.findByTestId("worker-setup-start")).toBeInTheDocument();
  }, LONG);

  it("a recovery-code setup keeps the manager's grant when the list fails, and Retry then pins the tablet", async () => {
    server.use(
      http.post("/api/auth/login", () => HttpResponse.json({ mfa_token: "setup-challenge", access_token: null, user: null })),
      http.post("/api/auth/totp/challenge", () => {
        calls.challenge += 1;
        return HttpResponse.json(OWNER);
      }),
    );
    const user = userEvent.setup();
    await openSetupWithFarmsUnavailable(user);
    await user.type(await screen.findByLabelText("Verification code"), "ABCDE-FGHJK");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    const panel = await screen.findByTestId("worker-setup-farms-unavailable", {}, { timeout: 5000 });
    expect(calls.challenge).toBe(1);
    await settle(50);
    // The recovery code was spent by the challenge: the grant it bought stays.
    expect(calls.logout + calls.logoutSession).toBe(0);
    expect(screen.getByTestId("session-user")).toHaveTextContent("owner@farm.in|unavailable");

    await user.click(within(panel).getByRole("button", { name: "Retry" }));
    await user.click(await screen.findByTestId("setup-farm-3"));

    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    expect(calls.enrol).toBe(1);
    expect(toastSuccess).toHaveBeenCalledWith("Tablet farm pinned.");
    // The setup ends as always once the farm is pinned: its own grant only.
    await waitFor(() => expect(calls.logoutSession).toBe(1));
    expect(calls.logout).toBe(0);
    expect(calls.challenge).toBe(1);
  }, LONG);

  it("the manager link revokes only the manager's own grant and keeps the tablet's farm and saved names", async () => {
    startSignedOut();
    const user = userEvent.setup();
    renderAt("/worker/login", <WorkerLoginPage />);
    expect(await screen.findByRole("button", { name: "Ravi" })).toBeInTheDocument();
    await waitFor(() => expect(localStorage.getItem(TABLET_ROSTER_STORAGE_KEY)).not.toBeNull());
    const savedNames = localStorage.getItem(TABLET_ROSTER_STORAGE_KEY);

    await user.click(screen.getByTestId("worker-manage-tablet"));
    await user.type(screen.getByLabelText("Email"), "owner@farm.in");
    await user.type(screen.getByLabelText("Password"), "owner-pass-123");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(
      await screen.findByText(
        "The tablet could not be taken off this farm — check the signal and try again. It stays on its farm.",
        {}, { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    await waitFor(() => expect(calls.logoutSession).toBe(1));
    expect(calls.logout).toBe(0);
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(localStorage.getItem(TABLET_ROSTER_STORAGE_KEY)).toBe(savedNames);
    expect(screen.getByTestId("session-user")).toHaveTextContent("signed out|none");
  }, LONG);
});

describe("Retry and Telugu on the tablet (security-11)", () => {
  it("Retry on the board opens the tablet's farm even past another tab's revoke tombstone", async () => {
    localStorage.setItem("goatfarm.farmId", "revoked:7");
    const user = userEvent.setup();
    renderAt("/worker", <WorkerBoardPage />);
    const panel = await screen.findByTestId("worker-farms-unavailable", {}, { timeout: 5000 });

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    expect(await screen.findByText(duty.title)).toBeInTheDocument();
    expect(currentRequestScope()?.farmScope).toBe("3");
    expect(calls.logout + calls.logoutSession).toBe(0);
  }, LONG);

  it("the PIN door's panel is in Telugu and names its buttons in their own words", async () => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    renderAt("/worker/login", <WorkerLoginPage />);

    const panel = await screen.findByTestId("worker-farms-unavailable", {}, { timeout: 5000 });
    await waitFor(() => expect(document.documentElement.lang).toBe("te"));
    const alert = within(panel).getByRole("alert");
    expect(alert).toHaveTextContent(te["worker.farmUnavailable.title"]!);
    expect(alert).toHaveTextContent(te["worker.farmUnavailable.description"]!);
    const retry = within(panel).getByRole("button", { name: te["common.retry"]! });
    const endShift = within(panel).getByTestId("worker-farms-end-shift");
    expect(endShift).toHaveTextContent(te["worker.endShift"]!);
    // The description tells the worker which buttons to tap: their labels.
    expect(te["worker.farmUnavailable.description"]).toContain(retry.textContent ?? "missing");
    expect(te["worker.farmUnavailable.description"]).toContain(te["worker.endShift"]!);
    expect(screen.queryByText("The farm did not load")).not.toBeInTheDocument();
  }, LONG);

  it("the setup's farm choice says it in Telugu, never 'no farms to pin'", async () => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    startSignedOut();
    localStorage.removeItem(TABLET_FARM_KEY);
    const user = userEvent.setup();
    renderAt("/worker/login", <WorkerLoginPage />);
    await waitFor(() => expect(document.documentElement.lang).toBe("te"));
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText(te["worker.setup.email"]!), "owner@farm.in");
    await user.type(screen.getByLabelText(te["worker.setup.password"]!), "owner-pass-123");
    await user.click(screen.getByRole("button", { name: te["worker.setup.continue"]! }));

    const panel = await screen.findByTestId("worker-setup-farms-unavailable", {}, { timeout: 5000 });
    const alert = within(panel).getByRole("alert");
    expect(alert).toHaveTextContent(te["farmSelect.loadFailed.title"]!);
    expect(alert).toHaveTextContent(te["farmSelect.loadFailed.description"]!);
    expect(within(panel).getByRole("button", { name: te["common.retry"]! })).toBeInTheDocument();
    expect(screen.queryByText(te["worker.setup.noFarms"]!)).not.toBeInTheDocument();
  }, LONG);
});
