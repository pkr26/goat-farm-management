/**
 * duties-10 independent tests (fe-worker-offline-8), on the real worker shell,
 * the real duty board and the real outbox (fake-indexeddb, MSW server).
 *
 * The finding: the tablet's saved-duties panel listed only the last 20 records
 * of any kind. Accepted receipts stay until the worker clears them, so after a
 * normal day of online work an older offline draft (Confirm, Discard) or a
 * refused action (Retry, Dismiss) fell out of the list while the header still
 * counted it. The draft was never sent, its duty stayed overdue, and the
 * duty's Done stayed locked on the board.
 *
 * These tests drive whole flows through the outbox and the board: a draft,
 * a refusal and a save left over 72 hours, each older than 25 accepted
 * receipts, resolved from the panel until the board frees or closes the duty;
 * every kind of saved duty at once against the header's counts; Clear
 * accepted and Show all next to saved duties that need action; the browser
 * opening or closing the panel by itself; the next worker and another farm on
 * the same tablet; and the panel in Telugu.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { interpolate, LanguageProvider } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { toast } from "@/lib/toast";
import {
  clearWorkerOutboxBackoff,
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  settleWorkerOperation,
  type WorkerOperation,
} from "@/lib/worker-outbox";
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

type SessionUser = { id: number; email: string; name: string; must_change_password: boolean };
type Farm = { id: number; name: string; location: null; timezone: string; role: null };

const WORKER_7: SessionUser = { id: 7, email: "lakshmi@farm.in", name: "Lakshmi", must_change_password: false };
const WORKER_8: SessionUser = { id: 8, email: "ravi@farm.in", name: "Ravi", must_change_password: false };
const FARM_3: Farm = { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null };
const FARM_4: Farm = { id: 4, name: "Second Farm", location: null, timezone: "Asia/Kolkata", role: null };

// One session object, as the real AuthProvider keeps it (a new user object
// on every render would restart the shell's outbox worker). A handover or a
// farm switch replaces its fields and re-renders.
const { session } = vi.hoisted(() => ({
  session: {
    signIn: () => undefined,
    signOut: () => Promise.resolve(),
    user: null as SessionUser | null,
    farmId: 3,
    farms: [] as Farm[],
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

type Scopes = { actorScope: string; farmScope: string };
const LAKSHMI_HERE: Scopes = { actorScope: "7", farmScope: "3" };
const RAVI_HERE: Scopes = { actorScope: "8", farmScope: "3" };
const LAKSHMI_FARM_4: Scopes = { actorScope: "7", farmScope: "4" };

/** A duty on the server's board, overdue since 1 December. */
function duty(id: number, title: string): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: "2026-12-01", status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-11-30T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false,
  };
}

const BOARD = [
  duty(11, "Scrub the water troughs"),
  duty(12, "Wean kid K-17 into the kid pen"),
  duty(13, "Lime the shed floor"),
];

/** Duties closed on the server. */
let closed: Set<number>;
/** Whether a POST reaches the server (the board read always does). */
let reachable: boolean;
/** Every POST that reached the server, in order, with its key. */
let posts: Array<{ path: string; key: string }>;
/** Duties whose Done the server refuses, with its answer (the duty stays). */
let refusals: Map<number, { status: number; detail: string }>;

beforeEach(() => {
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.info).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  clearWorkerOutboxBackoff();
  session.user = WORKER_7;
  session.farmId = 3;
  session.farms = [FARM_3];
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.localStorage.setItem("herdly.language", "en");
  closed = new Set();
  reachable = true;
  posts = [];
  refusals = new Map();
  vi.spyOn(window.navigator, "onLine", "get").mockReturnValue(true);
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.post("/api/auth/refresh", () => HttpResponse.json({ access_token: "worker-test-token", user: WORKER_7 })),
    http.get("/api/auth/farms", () => HttpResponse.json([FARM_3, FARM_4])),
    http.get("/api/tasks", () => {
      const pending = BOARD.filter((task) => !closed.has(task.id));
      return HttpResponse.json({
        today: [], overdue: pending, upcoming: [], awaiting: [], completed: [],
        today_total: 0, today_offset: 0, overdue_total: pending.length, overdue_offset: 0,
      });
    }),
    http.post("/api/tasks/:id/:kind", ({ params, request }) => {
      if (!reachable) return HttpResponse.error();
      const id = Number(params.id);
      posts.push({ path: `/api/tasks/${id}/${String(params.kind)}`, key: request.headers.get("Idempotency-Key") ?? "" });
      const refusal = refusals.get(id);
      if (refusal !== undefined) return HttpResponse.json({ detail: refusal.detail }, { status: refusal.status });
      closed.add(id);
      const task = BOARD.find((item) => item.id === id) ?? duty(id, `Duty ${id}`);
      return HttpResponse.json({ ...task, status: params.kind === "skip" ? "SKIPPED" : "DONE" });
    }),
  );
});

afterEach(() => {
  // TanStack's online state is module-wide: never leave it offline.
  window.dispatchEvent(new Event("online"));
  setCurrentFarmId(null);
  setAccessToken(null);
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// ---------------------------------------------------------------- helpers --

/** `count` duties done online and accepted by the server, from `firstTask`. */
async function saveAccepted(scopes: Scopes, firstTask: number, count: number): Promise<WorkerOperation[]> {
  const saved: WorkerOperation[] = [];
  for (let index = 0; index < count; index++) {
    const operation = await persistWorkerOperation(`/api/tasks/${firstTask + index}/complete`, undefined, scopes);
    await settleWorkerOperation(operation.id, "sent");
    saved.push(operation);
  }
  return saved;
}

/** A Done the server refused, kept on the tablet for review. */
async function saveRefusal(scopes: Scopes, task: number, status: number, detail: string): Promise<WorkerOperation> {
  const operation = await persistWorkerOperation(`/api/tasks/${task}/complete`, undefined, scopes);
  await settleWorkerOperation(operation.id, "review", status === 409 ? "conflict" : "rejected", status, detail);
  return operation;
}

/** A Done saved and still waiting to send. */
function saveWaiting(scopes: Scopes, task: number, kind: "complete" | "skip" = "complete"): Promise<WorkerOperation> {
  return persistWorkerOperation(`/api/tasks/${task}/${kind}`, undefined, scopes);
}

function saveDraft(scopes: Scopes, task: number): Promise<WorkerOperation> {
  return persistOfflineWorkerDraft(`/api/tasks/${task}/complete`, undefined, scopes);
}

function board(): ReactElement {
  return <WorkerShell><WorkerBoardPage /></WorkerShell>;
}

function placeholder(): ReactElement {
  return <WorkerShell><p>duty board</p></WorkerShell>;
}

async function renderTablet(ui: () => ReactElement = board, language: "en" | "te" = "en") {
  window.localStorage.setItem("herdly.language", language);
  const client = createTestQueryClient();
  const view = renderWithProviders(language === "te" ? <LanguageProvider>{ui()}</LanguageProvider> : ui(), client);
  await view.waitForAuthIdle();
  return { ...view, client };
}

/** The saved-duties panel, once it is drawn, found by its title as the worker
 * finds it. */
async function findPanel(title: string = en["worker.receipts.title"]): Promise<HTMLElement> {
  const panel = (await screen.findByText(title)).closest("details");
  expect(panel).not.toBeNull();
  return panel as HTMLElement;
}

/** The record ids a list of the panel shows, top to bottom (open or not). */
function rowsOf(list: HTMLElement): string[] {
  return Array.from(list.querySelectorAll<HTMLElement>(":scope > li"))
    .map((item) => (item.dataset.testid ?? "").replace(/^worker-receipt-/, ""));
}

const idsOf = (records: readonly WorkerOperation[]) => records.map((record) => record.id);

/** The newest `count` of these records, newest first. */
const newestFirst = (records: readonly WorkerOperation[], count: number) =>
  idsOf(records.slice(-count)).reverse();

function teluguOf(key: MessageKey): string {
  const value = te[key];
  expect(value, key).toBeTruthy();
  return value ?? "";
}

/** A tap on the panel's title (its summary). */
async function tapTitle(user: ReturnType<typeof userEvent.setup>, title: string = en["worker.receipts.title"]) {
  await user.click(screen.getByText(title));
}

// --------------------------------------------------- the finding, end to end --

describe("duties-10 independent: the finding's day on the real board", () => {
  it("an offline draft saved before 25 accepted duties is listed, open, with Confirm; Confirm sends that very draft once, and the duty leaves the board", async () => {
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    const accepted = await saveAccepted(LAKSHMI_HERE, 201, 25);
    // The window the panel used to draw (the last 20 records) misses it.
    expect(idsOf((await readWorkerOutbox(LAKSHMI_HERE)).slice(-20))).not.toContain(draft.id);

    const user = userEvent.setup();
    await renderTablet();

    // The duty card says it needs checking, and its Done is locked.
    const card = await screen.findByTestId("worker-duty-11");
    await waitFor(() => expect(card).toHaveAttribute("data-outbox-state", "review"));
    expect(within(card).getByTestId("complete-11")).toBeDisabled();
    // The panel opens by itself, and the draft is in it with its buttons.
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
    expect(screen.getByText("1 need review")).toBeInTheDocument();
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([draft.id]);
    expect(within(screen.getByTestId(`worker-receipt-${draft.id}`)).getByText(/Duty 11/)).toBeVisible();
    const confirm = screen.getByTestId(`worker-confirm-offline-${draft.id}`);
    expect(confirm).toBeVisible();
    expect(confirm).toBeEnabled();
    expect(screen.getByTestId(`worker-discard-offline-${draft.id}`)).toBeVisible();
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst(accepted, 20));
    expect(posts).toEqual([]);

    await user.click(confirm);

    // The draft itself goes, with its own key, exactly once.
    await waitFor(async () => {
      expect((await readWorkerOutbox(LAKSHMI_HERE)).find((record) => record.id === draft.id))
        .toMatchObject({ state: "sent" });
    });
    expect(posts).toEqual([{ path: "/api/tasks/11/complete", key: draft.idempotencyKey }]);
    // The board reloads after the send: the duty done offline leaves it.
    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
    expect(screen.getByTestId("complete-12")).toBeEnabled();
    expect(screen.queryByText("1 need review")).not.toBeInTheDocument();
    // The panel stays open on what happened; the confirmed draft is now the
    // oldest of 26 accepted receipts.
    expect(await findPanel()).toHaveAttribute("open");
    expect(screen.queryByTestId("worker-receipts-needs-action")).not.toBeInTheDocument();
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toHaveTextContent("Show all 26 accepted receipts");
    expect(toast.error).not.toHaveBeenCalled();
    expect(toast.success).toHaveBeenCalledWith(en["worker.receipts.offlineConfirmed"]);
  });

  it("a refusal saved before 25 accepted duties keeps Retry and Dismiss; dismissing it frees the duty's Done, and nothing is sent", async () => {
    const refusal = await saveRefusal(
      LAKSHMI_HERE, 12, 409, "Weaning is blocked by an active movement hold on this kid",
    );
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet();

    const card = await screen.findByTestId("worker-duty-12");
    await waitFor(() => expect(card).toHaveAttribute("data-outbox-state", "review"));
    expect(within(card).getByTestId("complete-12")).toBeDisabled();
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
    // The server's words stay on the receipt for the manager.
    expect(screen.getByTestId(`worker-receipt-detail-${refusal.id}`)).toHaveTextContent(
      "E409 · Weaning is blocked by an active movement hold on this kid",
    );
    expect(screen.getByTestId(`worker-retry-review-${refusal.id}`)).toBeVisible();
    const dismiss = screen.getByTestId(`worker-dismiss-review-${refusal.id}`);
    expect(dismiss).toBeVisible();

    await user.click(dismiss);
    const dialog = screen.getByRole("alertdialog", { name: en["worker.receipts.dismissTitle"] });
    // duties-11: the question shows the duty as the panel does (saved here
    // with no label, so by its number), then the sentence.
    expect(within(dialog).getByTestId("worker-dismiss-review-duty")).toHaveTextContent("Completed: Duty 12");
    expect(within(dialog).getByText(en["worker.receipts.dismissDescription"])).toBeVisible();
    await user.click(within(dialog).getByTestId("worker-dismiss-review-confirm"));

    await waitFor(async () => {
      expect(idsOf(await readWorkerOutbox(LAKSHMI_HERE))).not.toContain(refusal.id);
    });
    // The card is free again; the header no longer counts a review.
    await waitFor(() => expect(screen.getByTestId("worker-duty-12")).not.toHaveAttribute("data-outbox-state"));
    expect(screen.getByTestId("complete-12")).toBeEnabled();
    expect(screen.queryByText("1 need review")).not.toBeInTheDocument();
    expect(await findPanel()).toHaveAttribute("open");
    expect(screen.queryByTestId("worker-receipts-needs-action")).not.toBeInTheDocument();
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toHaveLength(20);
    expect(posts).toEqual([]);
    expect(toast.success).toHaveBeenCalledWith(en["worker.receipts.dismissSuccess"]);
  });

  it("a Done saved 73 hours ago, under 25 accepted, is kept for review when the signal returns: the panel opens with Retry, and Retry sends its original key once", async () => {
    const now = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(now - 73 * 60 * 60 * 1000);
    const old = await saveWaiting(LAKSHMI_HERE, 13);
    clock.mockRestore();
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet();

    // Never sent by itself: the drain kept it for review.
    await waitFor(async () => {
      expect((await readWorkerOutbox(LAKSHMI_HERE)).find((record) => record.id === old.id))
        .toMatchObject({ state: "review", reason: "stale-or-unsupported" });
    });
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([old.id]);
    expect(within(screen.getByTestId(`worker-receipt-${old.id}`)).getByText(en["worker.receipts.reviewHelp"])).toBeVisible();
    await waitFor(() => expect(screen.getByTestId("worker-duty-13")).toHaveAttribute("data-outbox-state", "review"));
    expect(posts).toEqual([]);

    await user.click(screen.getByTestId(`worker-retry-review-${old.id}`));

    await waitFor(() => expect(posts).toEqual([{ path: "/api/tasks/13/complete", key: old.idempotencyKey }]));
    await waitFor(async () => {
      expect((await readWorkerOutbox(LAKSHMI_HERE)).find((record) => record.id === old.id))
        .toMatchObject({ state: "sent" });
    });
    await waitFor(() => expect(screen.queryByTestId("worker-duty-13")).not.toBeInTheDocument());
    expect(posts).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("duties-10 independent: a refusal while the worker works online", () => {
  it("the board's own Done refused by the server opens the panel on that receipt; the other duties' Done still works", async () => {
    refusals.set(12, { status: 409, detail: "Weaning is blocked by an active movement hold on this kid" });
    const accepted = await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet();
    const panel = await findPanel();
    expect(panel).not.toHaveAttribute("open");

    await user.click(await screen.findByTestId("complete-11"));
    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
    expect(panel).not.toHaveAttribute("open");

    await user.click(screen.getByTestId("complete-12"));

    // Kept for review on the tablet; the panel opens on it, at the top of
    // the first list, with its buttons and the server's words.
    await waitFor(() => expect(panel).toHaveAttribute("open"));
    const refusal = (await readWorkerOutbox(LAKSHMI_HERE)).find((record) => record.path === "/api/tasks/12/complete");
    expect(refusal).toMatchObject({ state: "review", status: 409 });
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([refusal!.id]);
    expect(screen.getByTestId(`worker-retry-review-${refusal!.id}`)).toBeVisible();
    expect(screen.getByTestId(`worker-receipt-detail-${refusal!.id}`)).toHaveTextContent(
      "E409 · Weaning is blocked by an active movement hold on this kid",
    );
    expect(toast.error).toHaveBeenCalled();
    // Duty 11, sent from the board, is the newest accepted receipt.
    const sent11 = (await readWorkerOutbox(LAKSHMI_HERE)).find((record) => record.path === "/api/tasks/11/complete");
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))[0]).toBe(sent11!.id);
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toHaveTextContent(
      `Show all ${accepted.length + 1} accepted receipts`,
    );

    // Duty 12's card is locked; duty 13's Done is not, and goes through.
    await waitFor(() => expect(screen.getByTestId("worker-duty-12")).toHaveAttribute("data-outbox-state", "review"));
    expect(screen.getByTestId("complete-12")).toBeDisabled();
    await user.click(screen.getByTestId("complete-13"));
    await waitFor(() => expect(screen.queryByTestId("worker-duty-13")).not.toBeInTheDocument());
    // In the order tapped (the outbox's own replay of a duty the board is
    // sending carries the same key, so only first sends are compared).
    expect([...new Set(posts.map((post) => post.path))]).toEqual([
      "/api/tasks/11/complete", "/api/tasks/12/complete", "/api/tasks/13/complete",
    ]);
    expect(panel).toHaveAttribute("open");
  });
});

// ------------------------------------------- every saved duty needing action --

describe("duties-10 independent: every saved duty that waits or needs review is listed", () => {
  it("ten saved duties of every kind among 25 accepted: all listed oldest first, each with its own buttons, and the header's counts match the list", async () => {
    // No POST reaches the server: the saved duties waiting to send stay so.
    reachable = false;
    const waiting1 = await saveWaiting(LAKSHMI_HERE, 301);
    const refusal1 = await saveRefusal(LAKSHMI_HERE, 302, 409, "Task is not pending");
    const draft1 = await saveDraft(LAKSHMI_HERE, 303);
    const acceptedA = await saveAccepted(LAKSHMI_HERE, 401, 5);
    const skipWaiting = await saveWaiting(LAKSHMI_HERE, 304, "skip");
    const draft2 = await saveDraft(LAKSHMI_HERE, 305);
    const acceptedB = await saveAccepted(LAKSHMI_HERE, 406, 10);
    const refusal2 = await saveRefusal(LAKSHMI_HERE, 306, 403, "You do not have permission to complete this duty");
    const refusal3 = await saveRefusal(LAKSHMI_HERE, 307, 422, "Weights are missing for this weighing round");
    const acceptedC = await saveAccepted(LAKSHMI_HERE, 416, 10);
    const draft3 = await saveDraft(LAKSHMI_HERE, 308);
    const waiting3 = await saveWaiting(LAKSHMI_HERE, 309);
    const refusal4 = await saveRefusal(LAKSHMI_HERE, 310, 409, "Task is not pending");
    const accepted = [...acceptedA, ...acceptedB, ...acceptedC];

    await renderTablet(placeholder);

    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
    const needsAction = screen.getByTestId("worker-receipts-needs-action");
    expect(rowsOf(needsAction)).toEqual(idsOf([
      waiting1, refusal1, draft1, skipWaiting, draft2, refusal2, refusal3, draft3, waiting3, refusal4,
    ]));
    // The header counts exactly what the first list holds.
    expect(screen.getByTestId("worker-queue-depth")).toHaveTextContent("3 saved — will send when online");
    expect(screen.getByText("7 need review")).toBeInTheDocument();
    for (const record of [waiting1, skipWaiting, waiting3]) {
      const row = screen.getByTestId(`worker-receipt-${record.id}`);
      expect(row, record.id).toHaveTextContent(en["worker.receipts.pending"]);
      expect(within(row).queryAllByRole("button"), record.id).toEqual([]);
    }
    for (const record of [draft1, draft2, draft3]) {
      const row = screen.getByTestId(`worker-receipt-${record.id}`);
      expect(within(row).getAllByRole("button").map((button) => button.dataset.testid), record.id).toEqual([
        `worker-confirm-offline-${record.id}`, `worker-discard-offline-${record.id}`,
      ]);
      for (const button of within(row).getAllByRole("button")) {
        expect(button).toBeVisible();
        expect(button).toBeEnabled();
      }
    }
    for (const record of [refusal1, refusal2, refusal3, refusal4]) {
      const row = screen.getByTestId(`worker-receipt-${record.id}`);
      expect(within(row).getAllByRole("button").map((button) => button.dataset.testid), record.id).toEqual([
        `worker-retry-review-${record.id}`, `worker-dismiss-review-${record.id}`,
      ]);
      expect(within(row).getByTestId(`worker-receipt-detail-${record.id}`)).toBeVisible();
    }
    // Only the accepted history is capped: its newest 20, newest first.
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst(accepted, 20));
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toHaveTextContent("Show all 25 accepted receipts");
    // Every record of the outbox is in exactly one list or behind Show all.
    const listed = [...rowsOf(needsAction), ...rowsOf(screen.getByTestId("worker-receipts-accepted"))];
    expect(new Set(listed).size).toBe(listed.length);
    expect(listed).toHaveLength(30);
  });

  it("retrying an old refusal keeps it in the first list, in its place, as waiting to send; the panel stays open", async () => {
    reachable = false;
    const refusal = await saveRefusal(LAKSHMI_HERE, 12, 409, "Weaning is blocked by an active movement hold on this kid");
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
    expect(screen.getByText("2 need review")).toBeInTheDocument();

    await user.click(screen.getByTestId(`worker-retry-review-${refusal.id}`));

    await waitFor(() => expect(screen.getByText("1 need review")).toBeInTheDocument());
    const row = screen.getByTestId(`worker-receipt-${refusal.id}`);
    expect(row).toHaveTextContent(en["worker.receipts.pending"]);
    expect(within(row).queryAllByRole("button")).toEqual([]);
    expect(screen.getByTestId("worker-queue-depth")).toHaveTextContent("1 saved — will send when online");
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([refusal.id, draft.id]);
    expect(await findPanel()).toHaveAttribute("open");
    expect(screen.getByTestId(`worker-confirm-offline-${draft.id}`)).toBeVisible();
    expect((await readWorkerOutbox(LAKSHMI_HERE)).find((record) => record.id === refusal.id))
      .toMatchObject({ state: "pending", idempotencyKey: refusal.idempotencyKey });
  });

  it("discarding an old draft deletes only that draft and leaves the panel open on what remains", async () => {
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    const accepted = await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));

    await user.click(screen.getByTestId(`worker-discard-offline-${draft.id}`));

    await waitFor(() => expect(screen.queryByTestId(`worker-receipt-${draft.id}`)).not.toBeInTheDocument());
    expect(idsOf(await readWorkerOutbox(LAKSHMI_HERE))).toEqual(idsOf(accepted));
    expect(await findPanel()).toHaveAttribute("open");
    expect(screen.queryByTestId("worker-receipts-needs-action")).not.toBeInTheDocument();
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst(accepted, 20));
    expect(posts).toEqual([]);
  });

  it("Clear accepted takes only the accepted receipts (all 25, not the 20 shown); the saved duties needing action keep their buttons", async () => {
    const refusal = await saveRefusal(LAKSHMI_HERE, 12, 409, "Task is not pending");
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));

    await user.click(screen.getByTestId("worker-clear-accepted"));
    const dialog = await screen.findByRole("alertdialog", { name: en["worker.receipts.clearAcceptedTitle"] });
    expect(dialog).toHaveTextContent(interpolate(en["worker.receipts.clearAcceptedDescription"], { count: 25 }));
    await user.click(within(dialog).getByTestId("worker-clear-accepted-confirm"));

    await waitFor(() => expect(screen.queryByTestId("worker-receipts-accepted")).not.toBeInTheDocument());
    expect(screen.queryByTestId("worker-receipts-show-all-accepted")).not.toBeInTheDocument();
    expect(screen.queryByTestId("worker-clear-accepted")).not.toBeInTheDocument();
    expect(idsOf(await readWorkerOutbox(LAKSHMI_HERE))).toEqual([refusal.id, draft.id]);
    expect(await findPanel()).toHaveAttribute("open");
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([refusal.id, draft.id]);
    for (const id of [
      `worker-retry-review-${refusal.id}`, `worker-dismiss-review-${refusal.id}`,
      `worker-confirm-offline-${draft.id}`, `worker-discard-offline-${draft.id}`,
    ]) expect(screen.getByTestId(id), id).toBeVisible();
    expect(toast.success).toHaveBeenCalledWith(interpolate(en["worker.receipts.clearAcceptedSuccess"], { count: 25 }));
  });

  it("after Show all, a duty accepted later heads the full list, and the button stays away", async () => {
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    const accepted = await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
    await user.click(screen.getByTestId("worker-receipts-show-all-accepted"));
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst(accepted, 25));

    const later = await saveAccepted(LAKSHMI_HERE, 226, 1);

    await waitFor(() => expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toHaveLength(26));
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst([...accepted, ...later], 26));
    expect(screen.queryByTestId("worker-receipts-show-all-accepted")).not.toBeInTheDocument();
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([draft.id]);
  });

  it("at 21 accepted receipts it lists the newest 20 and offers 'Show all 21 accepted receipts'", async () => {
    const accepted = await saveAccepted(LAKSHMI_HERE, 201, 21);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    // Nothing needs the worker: the panel waits, closed, for a tap.
    const panel = await findPanel();
    expect(panel).not.toHaveAttribute("open");
    await tapTitle(user);
    expect(panel).toHaveAttribute("open");

    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst(accepted, 20));
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).not.toContain(accepted[0]!.id);
    const showAll = screen.getByTestId("worker-receipts-show-all-accepted");
    expect(showAll).toHaveTextContent("Show all 21 accepted receipts");
    await user.click(showAll);
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst(accepted, 21));
  });
});

// ------------------------------------------------------ the panel's open state --

describe("duties-10 independent: the panel's open state", () => {
  it("a close the browser makes by itself (find-in-page, an assistive tool) is kept: later reads leave it closed, and the next tap opens it", async () => {
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    const panel = await findPanel();
    await waitFor(() => expect(panel).toHaveAttribute("open"));

    // Not through the title: the element closes, and its toggle event fires.
    await act(async () => {
      (panel as HTMLDetailsElement).open = false;
      await settle(20);
    });
    expect(panel).not.toHaveAttribute("open");

    // A later read (one more accepted duty) leaves it closed.
    await saveAccepted(LAKSHMI_HERE, 226, 1);
    await waitFor(() => expect(screen.getByTestId("worker-receipts-show-all-accepted"))
      .toHaveTextContent("Show all 26 accepted receipts"));
    expect(panel).not.toHaveAttribute("open");

    // One tap opens it.
    await tapTitle(user);
    expect(panel).toHaveAttribute("open");
    expect(screen.getByTestId(`worker-confirm-offline-${draft.id}`)).toBeVisible();
  });

  it("an open the browser makes by itself is kept: later reads leave it open, and the next tap closes it", async () => {
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    const panel = await findPanel();
    expect(panel).not.toHaveAttribute("open");

    await act(async () => {
      (panel as HTMLDetailsElement).open = true;
      await settle(20);
    });
    expect(panel).toHaveAttribute("open");
    await saveAccepted(LAKSHMI_HERE, 226, 1);
    await waitFor(() => expect(screen.getByTestId("worker-receipts-show-all-accepted"))
      .toHaveTextContent("Show all 26 accepted receipts"));
    expect(panel).toHaveAttribute("open");

    // One tap closes it.
    await tapTitle(user);
    expect(panel).not.toHaveAttribute("open");
  });

  it("is drawn open from its first paint when a saved duty needs review: never inserted closed and opened afterwards", async () => {
    await saveDraft(LAKSHMI_HERE, 11);
    await saveAccepted(LAKSHMI_HERE, 201, 25);
    // Every insertion of a panel, and every later change of its open state.
    const inserted: boolean[] = [];
    const openedLater: Array<string | null> = [];
    const observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        if (mutation.type === "attributes" && mutation.target instanceof HTMLDetailsElement) {
          openedLater.push(mutation.oldValue);
        }
        for (const node of Array.from(mutation.addedNodes)) {
          if (!(node instanceof HTMLElement)) continue;
          const panels = node instanceof HTMLDetailsElement ? [node] : Array.from(node.querySelectorAll("details"));
          for (const panel of panels) inserted.push(panel.hasAttribute("open"));
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["open"], attributeOldValue: true });
    try {
      await renderTablet(placeholder);
      await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
      await act(async () => { await settle(20); });
    } finally {
      observer.disconnect();
    }
    expect(inserted).toEqual([true]);
    expect(openedLater).toEqual([]);
  });

  it("closed by the worker, it stays closed while the same receipts are read again, and opens for the next draft", async () => {
    reachable = false;
    const refusal = await saveRefusal(LAKSHMI_HERE, 12, 409, "Task is not pending");
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    const user = userEvent.setup();
    await renderTablet(placeholder);
    const panel = await findPanel();
    await waitFor(() => expect(panel).toHaveAttribute("open"));
    await tapTitle(user);
    expect(panel).not.toHaveAttribute("open");

    // The tablet comes back to the front, and a duty is accepted: the
    // refusal is the same one, and the panel stays closed.
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    await saveAccepted(LAKSHMI_HERE, 226, 1);
    await waitFor(() => expect(screen.getByTestId("worker-receipts-show-all-accepted"))
      .toHaveTextContent("Show all 26 accepted receipts"));
    expect(panel).not.toHaveAttribute("open");
    expect(screen.getByTestId(`worker-retry-review-${refusal.id}`)).not.toBeVisible();

    // An offline draft saved now needs the worker: the panel opens.
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    await waitFor(() => expect(panel).toHaveAttribute("open"));
    expect(screen.getByTestId(`worker-confirm-offline-${draft.id}`)).toBeVisible();
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([refusal.id, draft.id]);
  });
});

// ------------------------------------------------------------------ tenancy --

describe("duties-10 independent: one worker and one farm at a time", () => {
  it("the next worker on the tablet sees only their own saved duties, closed when none needs review; the first worker's draft opens the panel again on return", async () => {
    reachable = false;
    const lakshmiDraft = await saveDraft(LAKSHMI_HERE, 11);
    await saveAccepted(LAKSHMI_HERE, 201, 25);
    const raviWaiting = await saveWaiting(RAVI_HERE, 12);
    const raviAccepted = await saveAccepted(RAVI_HERE, 501, 2);

    const view = await renderTablet(placeholder);
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));
    expect(screen.getByTestId(`worker-confirm-offline-${lakshmiDraft.id}`)).toBeVisible();

    // Handover: Ravi signs in on the same tablet.
    setAccessToken("ravi-token", 8);
    session.user = WORKER_8;
    view.rerender(placeholder());
    await waitFor(() => expect(screen.getByTestId("worker-identity")).toHaveTextContent("Ravi"));
    await waitFor(() => expect(screen.queryByTestId(`worker-receipt-${raviWaiting.id}`)).toBeInTheDocument());

    expect(await findPanel()).not.toHaveAttribute("open");
    expect(screen.queryByTestId(`worker-receipt-${lakshmiDraft.id}`)).not.toBeInTheDocument();
    expect(screen.queryByTestId(`worker-confirm-offline-${lakshmiDraft.id}`)).not.toBeInTheDocument();
    expect(rowsOf(screen.getByTestId("worker-receipts-needs-action"))).toEqual([raviWaiting.id]);
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(newestFirst(raviAccepted, 2));
    expect(screen.queryByText(/need review/)).not.toBeInTheDocument();
    expect(screen.queryByTestId("worker-receipts-show-all-accepted")).not.toBeInTheDocument();

    // Lakshmi comes back: her draft still needs her, and the panel opens.
    setAccessToken("worker-test-token", 7);
    session.user = WORKER_7;
    view.rerender(placeholder());
    await waitFor(() => expect(screen.getByTestId("worker-identity")).toHaveTextContent("Lakshmi"));
    await waitFor(() => expect(screen.queryByTestId(`worker-confirm-offline-${lakshmiDraft.id}`)).toBeInTheDocument());
    expect(await findPanel()).toHaveAttribute("open");
    expect(screen.queryByTestId(`worker-receipt-${raviWaiting.id}`)).not.toBeInTheDocument();
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toHaveTextContent("Show all 25 accepted receipts");
  });

  it("another farm's saved duties never show: on the second farm the panel lists that farm's own, closed", async () => {
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    await saveAccepted(LAKSHMI_HERE, 201, 25);
    const elsewhere = await saveAccepted(LAKSHMI_FARM_4, 601, 1);

    const view = await renderTablet(placeholder);
    await waitFor(async () => expect(await findPanel()).toHaveAttribute("open"));

    setCurrentFarmId("4");
    session.farmId = 4;
    session.farms = [FARM_3, FARM_4];
    view.rerender(placeholder());
    await waitFor(() => expect(screen.queryByTestId(`worker-receipt-${elsewhere[0]!.id}`)).toBeInTheDocument());

    expect(await findPanel()).not.toHaveAttribute("open");
    expect(screen.queryByTestId(`worker-receipt-${draft.id}`)).not.toBeInTheDocument();
    expect(screen.queryByTestId("worker-receipts-needs-action")).not.toBeInTheDocument();
    expect(rowsOf(screen.getByTestId("worker-receipts-accepted"))).toEqual(idsOf(elsewhere));
    expect(screen.queryByText(/need review/)).not.toBeInTheDocument();
  });
});

// ------------------------------------------------------------------ Telugu --

describe("duties-10 independent: the panel in Telugu", () => {
  it("the finding's day in Telugu: the header, both lists and every button on the old receipts", async () => {
    const refusal = await saveRefusal(LAKSHMI_HERE, 12, 409, "Task is not pending");
    const draft = await saveDraft(LAKSHMI_HERE, 11);
    await saveAccepted(LAKSHMI_HERE, 201, 25);

    await renderTablet(placeholder, "te");

    const title = await screen.findByText(teluguOf("worker.receipts.title"));
    await waitFor(() => expect(title.closest("details")).toHaveAttribute("open"));
    expect(screen.getByText(interpolate(teluguOf("worker.receipts.reviewCount"), { count: 2 }))).toBeInTheDocument();
    expect(screen.getByText(teluguOf("worker.receipts.needsAction"))).toBeVisible();
    expect(screen.getByTestId("worker-receipts-needs-action")).toHaveAccessibleName(teluguOf("worker.receipts.needsAction"));
    expect(screen.getByTestId("worker-receipts-accepted")).toHaveAccessibleName(teluguOf("worker.receipts.acceptedList"));
    const buttons: Array<[string, MessageKey]> = [
      [`worker-retry-review-${refusal.id}`, "worker.receipts.retry"],
      [`worker-dismiss-review-${refusal.id}`, "worker.receipts.dismiss"],
      [`worker-confirm-offline-${draft.id}`, "worker.receipts.confirmOffline"],
      [`worker-discard-offline-${draft.id}`, "worker.receipts.discardOffline"],
    ];
    for (const [testId, key] of buttons) {
      const button = screen.getByTestId(testId);
      expect(button, testId).toBeVisible();
      expect(button, testId).toHaveTextContent(teluguOf(key));
    }
    expect(screen.getByTestId(`worker-receipt-${draft.id}`)).toHaveTextContent(teluguOf("worker.receipts.review"));
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toHaveTextContent(
      interpolate(teluguOf("worker.receipts.showAllAccepted"), { count: 25 }),
    );
    // No English label of the panel's new parts leaks into the Telugu panel.
    for (const key of ["worker.receipts.needsAction", "worker.receipts.acceptedList"] as const) {
      expect(screen.queryByText(en[key]), key).not.toBeInTheDocument();
    }
    expect(screen.queryByText(/Show all/)).not.toBeInTheDocument();
  });
});
