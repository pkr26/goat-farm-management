/**
 * grp-duties-1 (duties-07 with duties-09), independent tester, round 1: the
 * duty board's cards, with the worker shell's saved duties handed in through
 * WorkerOutboxContext, at a pinned 10:00 in Nizamabad on 16 Dec 2026.
 *
 * - duties-07 (product-ux-gaps-3): a cleaning duty the verifier sent back
 *   shows the 'Sent back' badge and the verifier's own words, wherever it is
 *   listed (overdue too) and whatever the words contain; the board's saved
 *   shift keeps them for the offline page.
 * - duties-09 (fe-worker-offline-7): with a saved action for the same duty
 *   the card shows that too, and locks or hides its buttons; the receipt of
 *   the Done the verifier rejected is history, so the redo is a new action;
 *   a Done or Skip the server refuses for good reloads the board, a refusal
 *   that is not definitive (429, 408) does not.
 *
 * A board read here starts at the pinned instant, so a saved duty settled
 * one millisecond later was "sent after the board was read".
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { readOfflineShift } from "@/lib/worker-offline-shift";
import {
  persistWorkerOperation,
  readWorkerOutbox,
  settleWorkerOperation,
  type WorkerOperation,
} from "@/lib/worker-outbox";
import { WorkerOutboxContext } from "@/lib/worker-outbox-context";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";
import { scoped } from "@/test/toast-scope";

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

/** 10:00 in Nizamabad (IST) on 16 Dec 2026. */
const NOW = new Date("2026-12-16T04:30:00Z");
const TODAY = "2026-12-16";
const TWO_DAYS_AGO = "2026-12-14";
const SCOPES = { actorScope: "7", farmScope: "3" };
const NOTE = "Trough still dirty – scrub and refill";

function duty(id: number, title: string, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: TODAY, status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-01T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false, ...overrides,
  };
}

/** Sent back by the Cleaner Manager this morning, as the worker view sends
 * it: PENDING again with the reason; the rejected attempt stays recorded. */
function sentBack(id: number, title: string, note: string, overrides: Partial<TaskOut> = {}): TaskOut {
  return duty(id, title, {
    verification_note: note, rejected_by_id: 2, rejected_at: "2026-12-16T04:00:00Z",
    completed_by_id: 7, completed_at: "2026-12-16T03:15:00Z", ...overrides,
  });
}

function record(
  id: string, task: number, state: WorkerOperation["state"], extra: Partial<WorkerOperation> = {},
): WorkerOperation {
  return {
    id, path: `/api/tasks/${task}/complete`, method: "POST", body: null, idempotencyKey: `key-${id}`,
    queuedAt: NOW.getTime() - 60_000, state, actorScope: "7", farmScope: "3", ...extra,
  };
}

/** The server's pending duties for this worker, today and overdue. */
let board: TaskOut[];
let boardReads: number;
/** Every POST the board sent: "<id> <action> <key>". */
let posts: string[];
/** The answer to the next POST (default: accepted). */
let answer: { status: number; detail: string } | null;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.info).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.sessionStorage.clear();
  board = [];
  boardReads = 0;
  posts = [];
  answer = null;
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "cleaner@farm.in", name: "Lakshmi", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    http.get("/api/tasks", () => {
      boardReads += 1;
      const pending = board.filter((task) => task.status === "PENDING");
      const today = pending.filter((task) => task.due_date === TODAY);
      const overdue = pending.filter((task) => task.due_date < TODAY);
      return HttpResponse.json({
        today, overdue, upcoming: [], awaiting: [], completed: [],
        today_total: today.length, today_offset: 0, overdue_total: overdue.length, overdue_offset: 0,
      });
    }),
    http.post("/api/tasks/:id/:action", ({ params, request }) => {
      const id = Number(params.id);
      posts.push(`${id} ${String(params.action)} ${request.headers.get("Idempotency-Key") ?? ""}`);
      if (answer !== null) return HttpResponse.json({ detail: answer.detail }, { status: answer.status });
      board = board.map((task) => (task.id === id ? { ...task, status: "DONE", verification_note: null } : task));
      return HttpResponse.json({ ...board.find((task) => task.id === id), status: "DONE" });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  setCurrentFarmId(null);
  window.localStorage.clear();
  window.sessionStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
});

function renderBoard(records: readonly WorkerOperation[] = [], language: Language = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const tree: ReactNode = (
    <LanguageProvider>
      <WorkerOutboxContext.Provider value={{ records }}>
        <WorkerBoardPage />
      </WorkerOutboxContext.Provider>
    </LanguageProvider>
  );
  return renderWithProviders(<>{tree}</>, createTestQueryClient());
}

describe("duties-07: the sent-back note on the tablet's duty card", () => {
  it("an overdue duty sent back shows the badge and the note beside its overdue mark, with Done and Skip live", async () => {
    board = [
      sentBack(21, "Clean water troughs in BREEDING pen", NOTE, { due_date: TWO_DAYS_AGO }),
      duty(22, "Sweep the kidding pen"),
    ];
    renderBoard();

    const card = await screen.findByTestId("worker-duty-21");
    expect(card.closest("section")).toHaveAttribute("aria-labelledby", "worker-overdue");
    expect(within(card).getByTestId("sent-back-badge-21")).toHaveTextContent("Sent back");
    expect(within(card).getByTestId("sent-back-21")).toHaveTextContent(`Sent back: ${NOTE}`);
    expect(within(card).getByText(translate("en", "worker.overdueSection"))).toBeInTheDocument();
    expect(card).toHaveAttribute("data-sent-back", "true");
    expect(within(card).getByTestId("complete-21")).toBeEnabled();
    expect(within(card).getByTestId("skip-21")).toBeEnabled();
    // The duty beside it was never sent back.
    const fresh = screen.getByTestId("worker-duty-22");
    expect(within(fresh).queryByTestId("sent-back-22")).toBeNull();
    expect(within(fresh).queryByTestId("sent-back-badge-22")).toBeNull();
  });

  it.each([
    ["replacement patterns", "Use $& soap, $' and $` and $$ — then refill"],
    ["braces that look like placeholders", "Refill {note} and {count} troughs"],
    ["markup", "<b>Scrub</b> the <i>trough</i> & refill"],
    ["Telugu typed by the verifier", "తొట్టి ఇంకా మురికిగా ఉంది – మళ్ళీ కడగండి"],
    ["the longest note the server takes (255 characters)", `${"Scrub the trough again ".repeat(11)}and refill`.slice(0, 255)],
  ])("shows a note with %s exactly as the verifier typed it", async (_case, note) => {
    expect(note.length).toBeLessThanOrEqual(255);
    board = [sentBack(23, "Clean water troughs", note)];
    renderBoard();

    const callout = await screen.findByTestId("sent-back-23");
    expect(callout.textContent).toBe(`Sent back: ${note}`);
    expect(callout.querySelector("b, i")).toBeNull();
  });

  it("te: the Telugu sentence carries the verifier's Telugu words unchanged", async () => {
    const note = "తొట్టి ఇంకా మురికిగా ఉంది – మళ్ళీ కడగండి";
    board = [sentBack(24, "Clean water troughs", note)];
    renderBoard([], "te");

    const callout = await screen.findByTestId("sent-back-24");
    expect(callout.textContent).toBe(`తిరిగి పంపారు: ${note}`);
    expect(screen.getByTestId("sent-back-badge-24")).toHaveTextContent("తిరిగి పంపారు");
  });

  it("the saved shift keeps the note of an overdue sent-back duty with its live actions, and none for the rest", async () => {
    board = [
      sentBack(25, "Clean water troughs in BREEDING pen", NOTE, { due_date: TWO_DAYS_AGO }),
      duty(26, "Sweep the kidding pen"),
    ];
    renderBoard();
    await screen.findByTestId("worker-duty-25");

    await waitFor(async () => expect((await readOfflineShift())?.tasks).toHaveLength(2));
    const shift = await readOfflineShift();
    expect(shift?.tasks.find((task) => task.id === 25)).toEqual({
      id: 25, title: "Clean water troughs in BREEDING pen", dueDate: TWO_DAYS_AGO,
      canComplete: true, canSkip: true, sentBackNote: NOTE,
    });
    expect(shift?.tasks.find((task) => task.id === 26)).not.toHaveProperty("sentBackNote");
  });
});

describe("duties-07 with duties-09: a sent-back duty and what the tablet holds for it", () => {
  it("a redo waiting to send: both badges and the note, and Done and Skip locked", async () => {
    board = [sentBack(31, "Clean water troughs", NOTE)];
    renderBoard([record("redo", 31, "pending")]);

    const card = await screen.findByTestId("worker-duty-31");
    expect(card).toHaveAttribute("data-outbox-state", "pending");
    expect(within(card).getByTestId("sent-back-badge-31")).toHaveTextContent("Sent back");
    expect(within(card).getByTestId("worker-duty-outbox-31")).toHaveTextContent("Saved on tablet");
    expect(within(card).getByTestId("sent-back-31")).toHaveTextContent(`Sent back: ${NOTE}`);
    expect(within(card).getByTestId("complete-31")).toBeDisabled();
    expect(within(card).getByTestId("skip-31")).toBeDisabled();
    fireEvent.click(within(card).getByTestId("complete-31"));
    fireEvent.click(within(card).getByTestId("skip-31"));
    await settle();
    expect(posts).toEqual([]);
    expect(await readWorkerOutbox(SCOPES)).toEqual([]);
  });

  it("a redo that needs checking: both badges and the note, and Done and Skip locked", async () => {
    board = [sentBack(32, "Clean water troughs", NOTE)];
    renderBoard([record("refused", 32, "review", {
      reason: "rejected", status: 403, detail: "Not allowed", settledAt: NOW.getTime(),
    })]);

    const card = await screen.findByTestId("worker-duty-32");
    expect(card).toHaveAttribute("data-outbox-state", "review");
    expect(within(card).getByTestId("worker-duty-outbox-32")).toHaveTextContent("Needs checking");
    expect(within(card).getByTestId("sent-back-32")).toBeInTheDocument();
    expect(within(card).getByTestId("complete-32")).toBeDisabled();
    expect(within(card).getByTestId("skip-32")).toBeDisabled();
  });

  it("a redo sent after the board was read: shown as sent, with no note and no actions until the reload", async () => {
    board = [sentBack(33, "Clean water troughs", NOTE)];
    renderBoard([record("redo", 33, "sent", { settledAt: NOW.getTime() + 1 })]);

    const card = await screen.findByTestId("worker-duty-33");
    expect(card).toHaveAttribute("data-outbox-state", "sent");
    expect(within(card).getByTestId("worker-duty-outbox-33")).toHaveTextContent("Sent");
    expect(within(card).queryByTestId("sent-back-33")).toBeNull();
    expect(within(card).queryByTestId("sent-back-badge-33")).toBeNull();
    expect(card).not.toHaveAttribute("data-sent-back");
    expect(within(card).queryByTestId("complete-33")).toBeNull();
    expect(within(card).queryByTestId("skip-33")).toBeNull();
  });

  it("the receipt of the Done the verifier rejected is history: the note shows, Done is live, and the redo is a new action with a new key", async () => {
    // This morning's Done, sent and accepted before the verifier's check.
    vi.setSystemTime(new Date(NOW.getTime() - 75 * 60_000));
    const first = await persistWorkerOperation("/api/tasks/34/complete", undefined, SCOPES, { key: "morning-key" });
    await settleWorkerOperation(first.id, "sent");
    vi.setSystemTime(NOW);
    const [receipt] = await readWorkerOutbox(SCOPES);
    expect(receipt).toMatchObject({ state: "sent", idempotencyKey: "morning-key" });

    board = [sentBack(34, "Clean water troughs", NOTE)];
    const user = userEvent.setup();
    renderBoard([receipt]);

    const card = await screen.findByTestId("worker-duty-34");
    expect(card).not.toHaveAttribute("data-outbox-state");
    expect(within(card).getByTestId("sent-back-34")).toHaveTextContent(`Sent back: ${NOTE}`);
    await user.click(within(card).getByTestId("complete-34"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      translate("en", "worker.completedToast"), scoped("task:34"),
    ));
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatch(/^34 complete /);
    expect(posts[0]).not.toContain("morning-key");
    const saved = await readWorkerOutbox(SCOPES);
    expect(saved.map((item) => item.state)).toEqual(["sent", "sent"]);
    expect(saved[1].idempotencyKey).not.toBe("morning-key");
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("duties-09: which refusals of the board's own Done or Skip reload the board", () => {
  it.each([
    ["a 404 (the duty was deleted)", 404, "Task not found", "complete"],
    ["a 409 on Skip (someone already closed it)", 409, "Task is not pending", "skip"],
    ["a 422", 422, "Invalid skip", "skip"],
  ] as const)("%s rolls the card back, reloads the board and keeps the receipt", async (_case, status, detail, action) => {
    board = [duty(41, "Clean the feeders"), duty(42, "Wash the milk cans")];
    const user = userEvent.setup();
    renderBoard();
    await screen.findByTestId(`${action}-41`);
    expect(boardReads).toBe(1);
    answer = { status, detail };
    // Meanwhile the duty left the worker's list on the server.
    board = board.filter((task) => task.id !== 41);

    await user.click(screen.getByTestId(`${action}-41`));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.any(String), scoped("task:41")));
    await waitFor(() => expect(boardReads).toBe(2));
    await waitFor(() => expect(screen.queryByTestId("worker-duty-41")).not.toBeInTheDocument());
    expect(await readWorkerOutbox(SCOPES)).toMatchObject([
      { path: `/api/tasks/41/${action}`, state: "review", status },
    ]);
    expect(screen.getByTestId("complete-42")).toBeEnabled();
  });

  it.each([
    ["a 429 (too many saves)", 429, "complete"],
    ["a 408 (the request timed out)", 408, "skip"],
  ] as const)("%s is not a refusal of the duty: no rollback, no reload, the action waits to send", async (_case, status, action) => {
    board = [duty(43, "Clean the feeders")];
    const user = userEvent.setup();
    renderBoard();
    await screen.findByTestId(`${action}-43`);
    answer = { status, detail: "Try again later" };

    await user.click(screen.getByTestId(`${action}-43`));

    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(
      translate("en", "worker.queuedToast"), scoped("task:43"),
    ));
    await settle(100);
    expect(boardReads).toBe(1);
    expect(toast.error).not.toHaveBeenCalled();
    expect(await readWorkerOutbox(SCOPES)).toMatchObject([{ path: `/api/tasks/43/${action}`, state: "pending" }]);
  });
});
