/**
 * duties-09 (fe-worker-offline-7) on the duty board itself:
 * - a Done the server refuses for good (409 'Task is not pending': someone
 *   already closed it) rolls the card back and then reloads the board, so
 *   the stale card does not stay on screen with its Done button;
 * - the board never reloads itself when the signal returns: the worker
 *   shell does that after its outbox has sent the saved duties (see
 *   layout.duties-09.reconnect.test.tsx), or the reload lands first and
 *   shows duties finished offline as still to do.
 */

import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";
import { scoped } from "@/test/toast-scope";

import WorkerBoardPage from "./page";

const { toastError } = vi.hoisted(() => ({ toastError: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: toastError },
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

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

/** The server's pending duties for this worker. */
let pending: TaskOut[] = [];
let boardReads = 0;

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  toastError.mockClear();
  pending = [duty(11, "Scrub the water troughs"), duty(12, "Sweep the kidding pen")];
  boardReads = 0;
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.get("/api/tasks", () => {
      boardReads += 1;
      return HttpResponse.json({
        today: pending, overdue: [], upcoming: [], awaiting: [], completed: [],
        today_total: pending.length, today_offset: 0, overdue_total: 0, overdue_offset: 0,
      });
    }),
  );
});

afterEach(() => {
  // The query client's online state is module-wide: never leave it offline.
  window.dispatchEvent(new Event("online"));
  setCurrentFarmId(null);
  vi.unstubAllGlobals();
});

describe("duties-09: the board after a refusal and on reconnect", () => {
  it("reloads the board after a 409, so a duty someone else closed leaves the board", async () => {
    server.use(
      http.post("/api/tasks/11/complete", () => {
        // The manager closed it on the web board a moment ago.
        pending = pending.filter((task) => task.id !== 11);
        return HttpResponse.json({ detail: "Task is not pending" }, { status: 409 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());
    await user.click(await screen.findByTestId("complete-11"));

    await waitFor(() => expect(toastError).toHaveBeenCalledWith(expect.any(String), scoped("task:11")));
    // Rolled back, then reloaded: the board now matches the server.
    await waitFor(() => expect(boardReads).toBe(2));
    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
    expect(screen.getByTestId("complete-12")).toBeEnabled();
    // The refusal stays on the tablet as a receipt for the manager.
    expect(await readWorkerOutbox({ actorScope: "7", farmScope: "3" })).toMatchObject([
      { path: "/api/tasks/11/complete", state: "review", reason: "conflict", status: 409 },
    ]);
  });

  it("reloads the board after any other definitive refusal too", async () => {
    server.use(
      http.post("/api/tasks/12/skip", () =>
        HttpResponse.json({ detail: "Not allowed" }, { status: 403 })),
    );
    const user = userEvent.setup();
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());
    await user.click(await screen.findByTestId("skip-12"));

    await waitFor(() => expect(toastError).toHaveBeenCalled());
    await waitFor(() => expect(boardReads).toBe(2));
  });

  it("does not reload itself when the signal returns", async () => {
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());
    await screen.findByTestId("worker-duty-11");
    expect(boardReads).toBe(1);

    await act(async () => {
      window.dispatchEvent(new Event("offline"));
    });
    await act(async () => {
      window.dispatchEvent(new Event("online"));
    });
    await settle(100);
    expect(boardReads).toBe(1);
  });
});
