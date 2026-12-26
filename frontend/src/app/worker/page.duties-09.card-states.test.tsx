/**
 * duties-09 (UI-053): each duty card shows what this tablet holds for it,
 * from the worker shell's saved duties (WorkerOutboxContext):
 * - a saved duty waiting to send: 'Saved on tablet', Done and Skip disabled;
 * - a saved duty needing review (a refusal, an offline draft, a stale save):
 *   'Needs checking', Done and Skip disabled; except the weighing round's
 *   'no weights yet' refusal, whose own sentence tells the Mover to tap Done
 *   again (duties-fu-03), so its Done stays;
 * - a duty sent after the board was read: shown as done ('Sent', no actions)
 *   until the board's refresh arrives; one sent before that read is history.
 */

import { fireEvent, screen, within } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { readWorkerOutbox, type WorkerOperation } from "@/lib/worker-outbox";
import { WorkerOutboxContext } from "@/lib/worker-outbox-context";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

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

/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const WEIGHING_DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, title: string, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: today(), status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-01T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false, ...overrides,
  };
}

function operation(id: string, task: number, state: WorkerOperation["state"], extra: Partial<WorkerOperation> = {}): WorkerOperation {
  return {
    id, path: `/api/tasks/${task}/complete`, method: "POST", body: null, idempotencyKey: `key-${id}`,
    queuedAt: Date.now() - 60_000, state, actorScope: "7", farmScope: "3", ...extra,
  };
}

const BOARD = [
  duty(11, "Scrub the water troughs"),
  duty(12, "Sweep the kidding pen"),
  duty(13, "Monthly weighing round — record weights; grow-out buckets first", { category: "WEIGHING" }),
  duty(14, "Refill the mineral licks"),
  duty(15, "Clean the feeders"),
  duty(16, "Wash the milk cans"),
  duty(17, "Lime the shed floor"),
];

let posts = 0;

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  posts = 0;
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.get("/api/tasks", () => HttpResponse.json({
      today: BOARD, overdue: [], upcoming: [], awaiting: [], completed: [],
      today_total: BOARD.length, today_offset: 0, overdue_total: 0, overdue_offset: 0,
    })),
    http.post("/api/tasks/:id/:action", () => {
      posts += 1;
      return HttpResponse.json({ detail: "unexpected" }, { status: 500 });
    }),
  );
});

afterEach(() => {
  setCurrentFarmId(null);
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
});

function renderWith(records: WorkerOperation[], language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const tree = (items: WorkerOperation[]): ReactNode => (
    <LanguageProvider>
      <WorkerOutboxContext.Provider value={{ records: items }}>
        <WorkerBoardPage />
      </WorkerOutboxContext.Provider>
    </LanguageProvider>
  );
  const view = renderWithProviders(<>{tree(records)}</>, createTestQueryClient());
  return { ...view, update: (items: WorkerOperation[]) => view.rerender(<>{tree(items)}</>) };
}

function badge(id: number): HTMLElement {
  return within(screen.getByTestId(`worker-duty-${id}`)).getByTestId(`worker-duty-outbox-${id}`);
}

describe("duties-09: a duty card shows what the tablet holds for it", () => {
  it("a duty saved on the tablet and waiting to send: 'Saved on tablet', Done and Skip disabled", async () => {
    renderWith([operation("p", 11, "pending")]);
    const card = await screen.findByTestId("worker-duty-11");

    expect(card).toHaveAttribute("data-outbox-state", "pending");
    expect(badge(11)).toHaveTextContent("Saved on tablet");
    expect(within(card).getByTestId("complete-11")).toBeDisabled();
    expect(within(card).getByTestId("skip-11")).toBeDisabled();
  });

  it("a re-tap on a saved duty sends nothing and saves no second action", async () => {
    renderWith([operation("p", 11, "pending")]);
    const card = await screen.findByTestId("worker-duty-11");

    fireEvent.click(within(card).getByTestId("complete-11"));
    fireEvent.click(within(card).getByTestId("skip-11"));
    await settle();
    expect(posts).toBe(0);
    expect(await readWorkerOutbox({ actorScope: "7", farmScope: "3" })).toEqual([]);
  });

  it.each([
    ["a refused Done", operation("r", 12, "review", { reason: "conflict", status: 409, detail: "Task is not pending", settledAt: Date.now() })],
    ["an offline draft waiting for the worker's confirmation", operation("r", 12, "review", { reason: "offline-untrusted" })],
    ["a save left too long to send", operation("r", 12, "review", { reason: "stale-or-unsupported", settledAt: Date.now() })],
  ])("%s: 'Needs checking', Done and Skip disabled", async (_case, record) => {
    renderWith([record]);
    const card = await screen.findByTestId("worker-duty-12");

    expect(card).toHaveAttribute("data-outbox-state", "review");
    expect(badge(12)).toHaveTextContent("Needs checking");
    expect(within(card).getByTestId("complete-12")).toBeDisabled();
    expect(within(card).getByTestId("skip-12")).toBeDisabled();
  });

  it("keeps Done on a weighing round refused for missing weights: its sentence says to tap Done again (duties-fu-03)", async () => {
    renderWith([operation("w", 13, "review", {
      reason: "conflict", status: 409, detail: WEIGHING_DETAIL, settledAt: Date.now(),
    })]);
    const card = await screen.findByTestId("worker-duty-13");

    expect(card).toHaveAttribute("data-outbox-state", "review");
    expect(badge(13)).toHaveTextContent("Needs checking");
    expect(within(card).getByTestId("complete-13")).toBeEnabled();
  });

  it("a duty sent after the board was read shows as done, with no actions, until the refresh", async () => {
    renderWith([operation("s", 14, "sent", { settledAt: Date.now() + 60_000 })]);
    const card = await screen.findByTestId("worker-duty-14");

    expect(card).toHaveAttribute("data-outbox-state", "sent");
    expect(badge(14)).toHaveTextContent("Sent");
    expect(within(card).queryByTestId("complete-14")).toBeNull();
    expect(within(card).queryByTestId("skip-14")).toBeNull();
  });

  it("a duty sent before the board was read is history: the board's answer stands", async () => {
    renderWith([operation("s", 15, "sent", { settledAt: Date.now() - 30_000 })]);
    const card = await screen.findByTestId("worker-duty-15");

    expect(card).not.toHaveAttribute("data-outbox-state");
    expect(within(card).queryByTestId("worker-duty-outbox-15")).toBeNull();
    expect(within(card).getByTestId("complete-15")).toBeEnabled();
  });

  it("a waiting save outranks an old receipt of the same duty, and a review outranks both", async () => {
    const view = renderWith([
      operation("old", 16, "sent", { settledAt: Date.now() + 60_000 }),
      operation("new", 16, "pending"),
    ]);
    expect(await screen.findByTestId("worker-duty-16")).toHaveAttribute("data-outbox-state", "pending");

    view.update([
      operation("old", 16, "pending"),
      operation("new", 16, "review", { reason: "rejected", status: 422, settledAt: Date.now() }),
    ]);
    expect(screen.getByTestId("worker-duty-16")).toHaveAttribute("data-outbox-state", "review");
  });

  it("leaves a duty with nothing saved on the tablet as it is", async () => {
    renderWith([operation("p", 11, "pending")]);
    const card = await screen.findByTestId("worker-duty-17");

    expect(card).not.toHaveAttribute("data-outbox-state");
    expect(within(card).queryByTestId("worker-duty-outbox-17")).toBeNull();
    expect(within(card).getByTestId("complete-17")).toBeEnabled();
    expect(within(card).getByTestId("skip-17")).toBeEnabled();
  });

  it("says each state in Telugu on the Telugu tablet", async () => {
    renderWith([
      operation("p", 11, "pending"),
      operation("r", 12, "review", { reason: "conflict", status: 409, settledAt: Date.now() }),
      operation("s", 14, "sent", { settledAt: Date.now() + 60_000 }),
    ], "te");
    await screen.findByTestId("worker-duty-11");

    expect(badge(11)).toHaveTextContent("టాబ్లెట్‌లో సేవ్ అయింది");
    expect(badge(12)).toHaveTextContent("తనిఖీ అవసరం");
    expect(badge(14)).toHaveTextContent("పంపబడింది");
  });
});
