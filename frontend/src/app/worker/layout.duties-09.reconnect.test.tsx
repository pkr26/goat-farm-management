/**
 * duties-09 (fe-worker-offline-7) on the real worker shell: the duty board
 * and the outbox must agree after the tablet gets its signal back.
 *
 * Before the fix the board reloaded itself the moment the signal returned
 * (TanStack's refetch on reconnect), usually before the shell's outbox had
 * sent the duties finished offline, so they came back as still to do; and
 * nothing reloaded the board once they were sent. A re-tap then saved a
 * second action with a new key, the server answered 'Task is not pending',
 * the tablet filed a 'needs review' receipt, and the work itself might be
 * done twice.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { toast } from "@/lib/toast";
import { clearWorkerOutboxBackoff, readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import { WorkerShell } from "./layout";
import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() },
}));

// One session object, as the real AuthProvider keeps it: a new user object
// on every render would restart the shell's outbox worker on every render.
const { session } = vi.hoisted(() => ({
  session: {
    signIn: () => undefined,
    signOut: () => Promise.resolve(),
    user: { id: 7, email: "cleaner@farm.in", name: "Lakshmi", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: () => undefined,
    refreshFarms: () => undefined,
    updateUser: () => undefined,
    getFarms: () => [],
  },
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => session,
}));

const SCOPES = { actorScope: "7", farmScope: "3" };

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, title: string): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: today(), status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-01T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false,
  };
}

const DUTIES = [duty(11, "Scrub the water troughs"), duty(12, "Sweep the kidding pen"), duty(13, "Lime the shed floor")];

/** Duties closed on the server, by this tablet or by someone else. */
let closed: Set<number>;
/** Duties someone else already closed: this tablet's Done is refused. */
let closedElsewhere: Set<number>;
/** Whether a POST reaches the server (the board read always does). */
let reachable: boolean;
/** What the tablet sent the server, in order. */
let requests: string[];
let completeKeys: Map<number, string[]>;
/** A board read waits here while set. */
let boardGate: Promise<void> | null;
let online: boolean;

beforeEach(() => {
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.info).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  clearWorkerOutboxBackoff();
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.localStorage.setItem("herdly.language", "en");
  closed = new Set();
  closedElsewhere = new Set();
  reachable = true;
  requests = [];
  completeKeys = new Map();
  boardGate = null;
  online = true;
  vi.spyOn(window.navigator, "onLine", "get").mockImplementation(() => online);
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "cleaner@farm.in", name: "Lakshmi", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    http.get("/api/tasks", async () => {
      requests.push("GET /api/tasks");
      if (boardGate !== null) await boardGate;
      const pending = DUTIES.filter((task) => !closed.has(task.id));
      return HttpResponse.json({
        today: pending, overdue: [], upcoming: [], awaiting: [], completed: [],
        today_total: pending.length, today_offset: 0, overdue_total: 0, overdue_offset: 0,
      });
    }),
    http.post("/api/tasks/:id/complete", ({ params, request }) => {
      if (!reachable) return HttpResponse.error();
      const id = Number(params.id);
      requests.push(`POST /api/tasks/${id}/complete`);
      const key = request.headers.get("Idempotency-Key") ?? "";
      const seen = completeKeys.get(id) ?? [];
      completeKeys.set(id, [...seen, key]);
      if (closedElsewhere.has(id) || (closed.has(id) && !seen.includes(key))) {
        return HttpResponse.json({ detail: "Task is not pending" }, { status: 409 });
      }
      closed.add(id);
      return HttpResponse.json({ ...DUTIES.find((task) => task.id === id), status: "DONE" });
    }),
  );
});

afterEach(() => {
  // TanStack's online state is module-wide: never leave it offline.
  window.dispatchEvent(new Event("online"));
  setCurrentFarmId(null);
  window.localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderTablet() {
  const client = createTestQueryClient();
  const view = renderWithProviders(
    <WorkerShell>
      <WorkerBoardPage />
    </WorkerShell>,
    client,
  );
  return { ...view, client };
}

/** The signal drops: the tablet knows it, and nothing reaches the server. */
async function loseSignal() {
  online = false;
  reachable = false;
  await act(async () => { window.dispatchEvent(new Event("offline")); });
}

async function regainSignal() {
  online = true;
  reachable = true;
  await act(async () => { window.dispatchEvent(new Event("online")); });
}

async function completeOffline(user: ReturnType<typeof userEvent.setup>, id: number) {
  const before = vi.mocked(toast.info).mock.calls.length;
  await user.click(await screen.findByTestId(`complete-${id}`));
  await waitFor(() => expect(vi.mocked(toast.info).mock.calls.length).toBe(before + 1));
}

describe("duties-09: the board after the signal returns, on the real worker shell", () => {
  it("sends the duties finished offline first, and only then reloads the board", async () => {
    const user = userEvent.setup();
    renderTablet();
    await screen.findByTestId("worker-duty-12");

    await loseSignal();
    await completeOffline(user, 11);
    await completeOffline(user, 12);
    expect((await readWorkerOutbox(SCOPES)).map((record) => record.state)).toEqual(["pending", "pending"]);
    // Each card says the duty is saved on this tablet.
    await waitFor(() => expect(screen.getByTestId("worker-duty-11")).toHaveAttribute("data-outbox-state", "pending"));
    expect(screen.getByTestId("worker-duty-12")).toHaveAttribute("data-outbox-state", "pending");

    requests = [];
    await regainSignal();

    await waitFor(async () => {
      expect((await readWorkerOutbox(SCOPES)).map((record) => record.state)).toEqual(["sent", "sent"]);
    });
    await waitFor(() => expect(requests).toContain("GET /api/tasks"));
    const firstRead = requests.indexOf("GET /api/tasks");
    const lastSend = Math.max(
      requests.lastIndexOf("POST /api/tasks/11/complete"),
      requests.lastIndexOf("POST /api/tasks/12/complete"),
    );
    expect(lastSend).toBeGreaterThan(-1);
    expect(firstRead).toBeGreaterThan(lastSend);

    // The reloaded board no longer lists the duties done offline.
    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
    expect(screen.queryByTestId("worker-duty-12")).not.toBeInTheDocument();
    expect(screen.getByTestId("complete-13")).toBeEnabled();
    expect(toast.error).not.toHaveBeenCalled();
    expect(completeKeys.get(11)).toHaveLength(1);
    expect(completeKeys.get(12)).toHaveLength(1);
  });

  it("a saved duty on a reloaded board stays locked, and once it is sent it shows as done until the reload", async () => {
    const user = userEvent.setup();
    const { client } = renderTablet();
    await screen.findByTestId("worker-duty-11");

    // No signal for the POST, but the tablet does not know yet: Done is
    // saved on the tablet, and a board read still answers.
    online = false;
    reachable = false;
    await completeOffline(user, 11);
    await act(async () => { await client.refetchQueries({ queryKey: ["/api/tasks"] }); });

    // The server still lists duty 11: the card is the saved duty, locked.
    const card = await screen.findByTestId("worker-duty-11");
    await waitFor(() => expect(card).toHaveAttribute("data-outbox-state", "pending"));
    expect(within(card).getByTestId("worker-duty-outbox-11")).toHaveTextContent("Saved on tablet");
    expect(within(card).getByTestId("complete-11")).toBeDisabled();
    within(card).getByTestId("complete-11").click();
    await settle();
    expect(await readWorkerOutbox(SCOPES)).toHaveLength(1);

    // The signal returns; the board's reload is held up on a slow link.
    let releaseBoard!: () => void;
    boardGate = new Promise<void>((resolve) => { releaseBoard = resolve; });
    await regainSignal();
    await waitFor(async () => expect((await readWorkerOutbox(SCOPES))[0]?.state).toBe("sent"));

    // Sent, and the board has not caught up: shown as done, nothing to tap.
    await waitFor(() => expect(screen.getByTestId("worker-duty-11")).toHaveAttribute("data-outbox-state", "sent"));
    expect(within(screen.getByTestId("worker-duty-11")).getByTestId("worker-duty-outbox-11")).toHaveTextContent("Sent");
    expect(screen.queryByTestId("complete-11")).toBeNull();
    expect(screen.queryByTestId("skip-11")).toBeNull();

    await act(async () => { releaseBoard(); });
    boardGate = null;
    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
    const records = await readWorkerOutbox(SCOPES);
    expect(records).toHaveLength(1);
    expect(records[0]).toMatchObject({ state: "sent" });
    expect(completeKeys.get(11)).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("reloads the board after the server refuses a duty saved offline, so the closed duty leaves the board", async () => {
    const user = userEvent.setup();
    renderTablet();
    await screen.findByTestId("worker-duty-12");

    await loseSignal();
    await completeOffline(user, 12);
    // Meanwhile the manager closed it on the web board.
    closed.add(12);
    closedElsewhere.add(12);

    requests = [];
    await regainSignal();
    await waitFor(async () => {
      expect((await readWorkerOutbox(SCOPES))[0]).toMatchObject({ state: "review", status: 409 });
    });
    await waitFor(() => expect(screen.queryByTestId("worker-duty-12")).not.toBeInTheDocument());
    expect(requests.indexOf("GET /api/tasks")).toBeGreaterThan(requests.indexOf("POST /api/tasks/12/complete"));
    expect(completeKeys.get(12)).toHaveLength(1);
  });
});
