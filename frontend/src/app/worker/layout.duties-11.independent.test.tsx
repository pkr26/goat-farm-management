/**
 * duties-11 independent tests (fe-worker-offline-9) on the real worker shell,
 * the real duty board, the real offline page and the real outbox
 * (fake-indexeddb, MSW server).
 *
 * The finding: a worker must inspect and confirm every action recorded on
 * /worker/offline before it is sent, but each saved-duties row said only
 * 'Duty 4821' and its state: no duty name, no due date, not whether it was a
 * Done or a Skip, and nothing to say it was recorded without sign-in, maybe by
 * someone else holding the open tablet. Lakshmi confirmed blind, and a skip of
 * a quarantine duty was recorded as her decision.
 *
 * These tests drive the whole day: the board is read online (which saves the
 * shift for the offline page), the signal drops, someone records a Done and a
 * Skip on the offline page, Lakshmi signs in again and reads each draft
 * before she confirms one and discards the other; the board's own refused
 * Done and its Dismiss question; actions an older build saved; the next
 * worker on the same tablet; a label holding text that looks like markup or
 * placeholders; and the whole flow in Telugu.
 */

import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setActiveLanguage } from "@/lib/active-language";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { formatDate, formatFarmDateTime } from "@/lib/format";
import { interpolate, LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
import { toast } from "@/lib/toast";
import { readOfflineShift } from "@/lib/worker-offline-shift";
import {
  clearWorkerOutboxBackoff,
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  settleWorkerOperation,
  WORKER_OUTBOX_DB,
  type WorkerOperation,
} from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";
import OfflineWorkerPage from "./offline/page";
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

const LAKSHMI: SessionUser = { id: 7, email: "lakshmi@farm.in", name: "Lakshmi", must_change_password: false };
const RAVI: SessionUser = { id: 8, email: "ravi@farm.in", name: "Ravi", must_change_password: false };
const FARM_3: Farm = { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null };

// One session object, as the real AuthProvider keeps it; a sign-in or a
// handover replaces its fields before the next render.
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

const LAKSHMI_HERE = { actorScope: "7", farmScope: "3" };
const RAVI_HERE = { actorScope: "8", farmScope: "3" };

/** A farm instant in Asia/Kolkata (UTC+5:30) on 14 December 2026. */
const ist = (hour: number, minute: number) => Date.UTC(2026, 11, 14, hour, minute) - 330 * 60_000;
const SHIFT_START = ist(6, 0);
const DONE_TAPPED = ist(7, 15);
const SKIP_TAPPED = ist(7, 20);
const SIGNED_IN_AGAIN = ist(9, 0);

const TROUGHS = "Scrub the water troughs";
const TICK_SPRAY = "Spray the quarantine shed for ticks";
const LIMP = "Check the limp";
/** A duty the manager wrote in Telugu: scrub the water troughs. */
const TELUGU_TROUGHS = "నీటి తొట్లు శుభ్రం చేయండి";

function duty(id: number, title: string, due: string, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: due, status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-10T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false, animal_tag: null,
    ...overrides,
  };
}

/** A generated duty about one doe, titled in the tablet's language. */
const MOVE_D204 = duty(21, "Move D-204 to RESTING after postpartum recovery", "2026-12-13", {
  title_key: "move_to_resting",
  title_args: { tag: "D-204", bucket: "RESTING" },
  category: "BUCKET_MOVE",
  auto_generated: true,
  animal_id: 204,
  animal_tag: "D-204",
});

/** The server's open duties; a POST closes its duty unless refused. */
let board: TaskOut[];
let refusals: Map<number, { status: number; detail: string }>;
let reachable: boolean;
/** Every POST that reached the server: where, its key, its body and headers. */
let posts: Array<{ path: string; key: string; body: string; headers: string }>;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(SHIFT_START);
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.info).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  clearWorkerOutboxBackoff();
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  signIn(LAKSHMI);
  board = [duty(31, TROUGHS, "2026-12-14"), duty(32, TICK_SPRAY, "2026-12-13")];
  refusals = new Map();
  reachable = true;
  posts = [];
  vi.spyOn(window.navigator, "onLine", "get").mockReturnValue(true);
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.post("/api/auth/refresh", () => {
      const user = session.user;
      return user === null
        ? HttpResponse.json({ detail: "Not signed in" }, { status: 401 })
        : HttpResponse.json({ access_token: "worker-test-token", user });
    }),
    http.get("/api/auth/farms", () => HttpResponse.json([FARM_3])),
    http.get("/api/tasks", () => {
      const today = board.filter((task) => task.due_date === "2026-12-14");
      const overdue = board.filter((task) => task.due_date < "2026-12-14");
      return HttpResponse.json({
        today, overdue, upcoming: [], awaiting: [], completed: [],
        today_total: today.length, today_offset: 0, overdue_total: overdue.length, overdue_offset: 0,
      });
    }),
    http.post("/api/tasks/:id/:kind", async ({ params, request }) => {
      if (!reachable) return HttpResponse.error();
      const id = Number(params.id);
      posts.push({
        path: new URL(request.url).pathname,
        key: request.headers.get("Idempotency-Key") ?? "",
        body: await request.text(),
        headers: JSON.stringify([...request.headers.entries()]),
      });
      const refusal = refusals.get(id);
      if (refusal !== undefined) return HttpResponse.json({ detail: refusal.detail }, { status: refusal.status });
      const task = board.find((item) => item.id === id) ?? duty(id, `Duty ${id}`, "2026-12-14");
      board = board.filter((item) => item.id !== id);
      return HttpResponse.json({ ...task, status: params.kind === "skip" ? "SKIPPED" : "DONE" });
    }),
  );
});

afterEach(() => {
  // TanStack's online state is module-wide: never leave it offline.
  window.dispatchEvent(new Event("online"));
  vi.useRealTimers();
  setCurrentFarmId(null);
  setAccessToken(null);
  window.localStorage.clear();
  window.sessionStorage.clear();
  document.documentElement.lang = "en";
  setActiveLanguage("en");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// ---------------------------------------------------------------- helpers --

function signIn(user: SessionUser): void {
  session.user = user;
  session.farmId = 3;
  session.farms = [FARM_3];
  setAccessToken("worker-test-token", user.id);
  setCurrentFarmId("3");
}

/** The tablet loses its server session (signal gone, tab reloaded). */
function signOut(): void {
  session.user = null;
  setAccessToken(null);
  setCurrentFarmId(null);
}

function tablet(): ReactElement {
  return <WorkerShell><WorkerBoardPage /></WorkerShell>;
}

async function renderTablet(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(<LanguageProvider>{tablet()}</LanguageProvider>, createTestQueryClient());
  await view.waitForAuthIdle();
  return view;
}

/** The board read online saves the shift the offline page reopens. */
async function readBoardOnline(language: "en" | "te" = "en") {
  const view = await renderTablet(language);
  await screen.findByTestId(`worker-duty-${board[0]!.id}`);
  await waitFor(() => expect(window.sessionStorage.getItem("herdly:offline-shift:v1")).not.toBeNull());
  // Let the snapshot's IndexedDB write commit before the tab goes away.
  await waitFor(async () => expect((await readOfflineShift())?.tasks.length).toBe(board.length));
  view.unmount();
}

/** The offline page, opened with no server session in the same tab. */
function renderOfflinePage(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return render(<LanguageProvider><OfflineWorkerPage /></LanguageProvider>);
}

async function tapOffline(testId: string, at: number) {
  vi.setSystemTime(at);
  const before = vi.mocked(toast.info).mock.calls.length;
  await act(async () => { screen.getByTestId(testId).click(); });
  await waitFor(() => expect(vi.mocked(toast.info).mock.calls.length).toBe(before + 1));
}

function teluguOf(key: MessageKey): string {
  const value = te[key];
  expect(value, key).toBeTruthy();
  return value ?? "";
}

const lineOf = (record: WorkerOperation) => screen.getByTestId(`worker-receipt-line-${record.id}`);
const metaOf = (record: WorkerOperation) => screen.getByTestId(`worker-receipt-meta-${record.id}`);
const rowOf = (record: WorkerOperation) => screen.getByTestId(`worker-receipt-${record.id}`);

async function recordFor(scopes: typeof LAKSHMI_HERE, path: string): Promise<WorkerOperation> {
  const record = (await readWorkerOutbox(scopes)).find((item) => item.path === path);
  expect(record, path).toBeDefined();
  return record!;
}

/** Put records straight into the device store, as an older build left them. */
async function seed(records: Array<Record<string, unknown>>): Promise<void> {
  await readWorkerOutbox(LAKSHMI_HERE);
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(WORKER_OUTBOX_DB, 1);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(["operations", "meta"], "readwrite");
      for (const record of records) tx.objectStore("operations").put(record);
      tx.objectStore("meta").put({
        key: "sequence",
        value: Math.max(0, ...records.map((record) => Number(record.sequence ?? 0))),
      });
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error);
    });
  } finally { db.close(); }
}

const recordedAt = (instant: number, language: "en" | "te" = "en") =>
  interpolate(language === "en" ? en["worker.receipts.recordedAt"] : teluguOf("worker.receipts.recordedAt"), {
    time: formatFarmDateTime(new Date(instant).toISOString()),
  });

// --------------------------------------------------- the finding, end to end --

describe("duties-11 independent: Lakshmi reads each offline draft before she confirms it", () => {
  it("a Done and someone's Skip recorded offline name their duties, Done or Skip, due date and time, and 'Recorded without sign-in'; she discards the Skip and confirms the Done, which alone is sent, with no label on the wire", async () => {
    await readBoardOnline();
    signOut();

    // The signal is gone; the tab reloads into the offline page. Lakshmi
    // taps Done on the troughs; someone else holding the tablet skips the
    // tick spray of the quarantine shed.
    const offline = renderOfflinePage();
    expect(await screen.findByText(TROUGHS)).toBeVisible();
    await tapOffline("offline-complete-31", DONE_TAPPED);
    await tapOffline("offline-skip-32", SKIP_TAPPED);
    const done = await recordFor(LAKSHMI_HERE, "/api/tasks/31/complete");
    const skip = await recordFor(LAKSHMI_HERE, "/api/tasks/32/skip");
    expect(done).toMatchObject({ state: "review", origin: "offline-draft", display: { title: TROUGHS, dueDate: "2026-12-14" } });
    expect(skip).toMatchObject({ state: "review", origin: "offline-draft", display: { title: TICK_SPRAY, dueDate: "2026-12-13" } });
    // Only the action itself and its own duty's label are kept with it.
    expect(JSON.stringify(skip)).not.toContain(TROUGHS);
    expect(JSON.stringify(done)).not.toContain(TICK_SPRAY);
    expect(JSON.stringify(done)).not.toContain("Tablet Farm");
    offline.unmount();

    // The signal is back and Lakshmi signs in.
    vi.setSystemTime(SIGNED_IN_AGAIN);
    signIn(LAKSHMI);
    const user = userEvent.setup();
    await renderTablet();
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));

    // The Done: what, when due, when recorded, and recorded without sign-in.
    expect(lineOf(done)).toHaveTextContent(`Completed: ${TROUGHS}`);
    expect(rowOf(done)).toHaveAttribute("data-kind", "complete");
    expect(metaOf(done)).toHaveTextContent(`Due 14 Dec 2026 · ${recordedAt(DONE_TAPPED)}`);
    expect(metaOf(done)).toHaveTextContent("Recorded 14 Dec 2026, 7:15 am");
    expect(within(rowOf(done)).getByTestId(`worker-receipt-offline-${done.id}`)).toHaveTextContent(
      en["worker.receipts.recordedOffline"],
    );
    expect(rowOf(done)).toHaveTextContent(en["worker.receipts.offlineHelp"]);
    // The Skip says Skipped, never Completed, with its own due date and time.
    expect(lineOf(skip)).toHaveTextContent(`Skipped: ${TICK_SPRAY}`);
    expect(lineOf(skip)).not.toHaveTextContent("Completed");
    expect(rowOf(skip)).toHaveAttribute("data-kind", "skip");
    expect(metaOf(skip)).toHaveTextContent(`Due 13 Dec 2026 · ${recordedAt(SKIP_TAPPED)}`);
    expect(within(rowOf(skip)).getByTestId(`worker-receipt-offline-${skip.id}`)).toBeVisible();
    // No row names a duty by a number the board never shows.
    expect(screen.getByTestId("worker-receipts")).not.toHaveTextContent(/Duty \d/);
    expect(posts).toEqual([]);

    // She did not record the Skip: she discards it. Nothing is sent, and the
    // tick spray is free on the board again.
    await user.click(screen.getByTestId(`worker-discard-offline-${skip.id}`));
    await waitFor(() => expect(screen.queryByTestId(`worker-receipt-${skip.id}`)).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByTestId("worker-duty-32")).not.toHaveAttribute("data-outbox-state"));
    expect(screen.getByTestId("skip-32")).toBeEnabled();
    expect((await readWorkerOutbox(LAKSHMI_HERE)).map((record) => record.id)).toEqual([done.id]);

    // She did record the Done: she confirms it, and only it is sent, with its
    // own key. duties-02: its body is the moment it was recorded on the
    // offline page (7:15), not when she confirmed it (9:00); no label.
    await user.click(screen.getByTestId(`worker-confirm-offline-${done.id}`));
    await waitFor(async () => expect(await recordFor(LAKSHMI_HERE, done.path)).toMatchObject({ state: "sent" }));
    expect(posts.map(({ path, key, body }) => ({ path, key, body }))).toEqual([
      {
        path: "/api/tasks/31/complete", key: done.idempotencyKey,
        body: JSON.stringify({ performed_at: new Date(DONE_TAPPED).toISOString() }),
      },
    ]);
    for (const text of [TROUGHS, "2026-12-14", "offline-draft", "Recorded"]) {
      expect(posts[0]!.headers, text).not.toContain(text);
    }
    // The accepted receipt still names the duty and still says it was
    // recorded without sign-in; the board drops the duty.
    await waitFor(() => expect(rowOf(done)).toHaveTextContent(en["worker.receipts.sent"]));
    expect(lineOf(done)).toHaveTextContent(`Completed: ${TROUGHS}`);
    expect(screen.getByTestId(`worker-receipt-offline-${done.id}`)).toBeVisible();
    expect(rowOf(done)).not.toHaveTextContent(en["worker.receipts.offlineHelp"]);
    expect(await recordFor(LAKSHMI_HERE, done.path)).toMatchObject({
      origin: "offline-draft", display: { title: TROUGHS, dueDate: "2026-12-14" },
    });
    await waitFor(() => expect(screen.queryByTestId("worker-duty-31")).not.toBeInTheDocument());
    expect(screen.getByTestId("worker-duty-32")).toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();
  }, 30_000);

  it("the same flow in Telugu: each draft keeps the title the offline page showed, and the panel reads Done and Skip with the Telugu words, due date and offline mark", async () => {
    // A generated duty titled in Telugu, and one the manager wrote in Telugu.
    board = [MOVE_D204, duty(33, TELUGU_TROUGHS, "2026-12-14")];
    await readBoardOnline("te");
    signOut();

    const offline = renderOfflinePage("te");
    const teluguTitle = resolveTaskTitle(MOVE_D204, "te");
    expect(teluguTitle).not.toBe(MOVE_D204.title);
    // The offline page shows the title the board showed in Telugu.
    expect(within(await screen.findByTestId("offline-duty-21")).getByRole("heading")).toHaveTextContent(teluguTitle);
    await tapOffline("offline-complete-21", DONE_TAPPED);
    await tapOffline("offline-skip-33", SKIP_TAPPED);
    const done = await recordFor(LAKSHMI_HERE, "/api/tasks/21/complete");
    const skip = await recordFor(LAKSHMI_HERE, "/api/tasks/33/skip");
    expect(done).toMatchObject({ origin: "offline-draft", display: { title: teluguTitle, dueDate: "2026-12-13" } });
    expect(skip).toMatchObject({ origin: "offline-draft", display: { title: TELUGU_TROUGHS, dueDate: "2026-12-14" } });
    offline.unmount();

    vi.setSystemTime(SIGNED_IN_AGAIN);
    signIn(LAKSHMI);
    const user = userEvent.setup();
    await renderTablet("te");
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));

    expect(lineOf(done)).toHaveTextContent(interpolate(teluguOf("worker.receipts.completedLine"), { title: teluguTitle }));
    expect(lineOf(skip)).toHaveTextContent(interpolate(teluguOf("worker.receipts.skippedLine"), { title: TELUGU_TROUGHS }));
    expect(lineOf(skip)).not.toHaveTextContent(teluguOf("worker.complete"));
    expect(metaOf(done)).toHaveTextContent(
      interpolate(teluguOf("worker.receipts.due"), { date: formatDate("2026-12-13", "te") }),
    );
    expect(metaOf(done)).toHaveTextContent(recordedAt(DONE_TAPPED, "te"));
    expect(metaOf(skip)).toHaveTextContent(recordedAt(SKIP_TAPPED, "te"));
    // The title names D-204 already; an offline draft carries no tag anyway.
    expect(metaOf(done)).not.toHaveTextContent(interpolate(teluguOf("worker.receipts.animal"), { tag: "D-204" }));
    for (const record of [done, skip]) {
      expect(screen.getByTestId(`worker-receipt-offline-${record.id}`)).toHaveTextContent(
        teluguOf("worker.receipts.recordedOffline"),
      );
      expect(rowOf(record)).toHaveTextContent(teluguOf("worker.receipts.offlineHelp"));
      // No English leaks into a Telugu row.
      expect(rowOf(record)).not.toHaveTextContent(/Skipped|Completed|Due |Recorded|Duty /);
    }

    await user.click(screen.getByTestId(`worker-confirm-offline-${skip.id}`));
    await waitFor(() => expect(posts.map((post) => post.path)).toEqual(["/api/tasks/33/skip"]));
    // The Skip's request is the Telugu skip reason and, since duties-02, the
    // moment it was recorded offline; no label.
    expect(JSON.parse(posts[0]!.body)).toEqual({
      reason: teluguOf("worker.skipReason"), performed_at: new Date(SKIP_TAPPED).toISOString(),
    });
    // The body is exactly those two fields (above); the recorded moment's ISO
    // text may hold the same calendar day as the label's due date, so the day
    // is checked only where no time travels: the headers.
    for (const text of [TELUGU_TROUGHS, teluguTitle]) {
      expect(posts[0]!.body, text).not.toContain(text);
    }
    for (const text of [TELUGU_TROUGHS, teluguTitle, "2026-12-14"]) {
      expect(posts[0]!.headers, text).not.toContain(text);
    }
    await waitFor(() => expect(rowOf(skip)).toHaveTextContent(teluguOf("worker.receipts.sent")));
    expect(screen.getByTestId(`worker-receipt-offline-${skip.id}`)).toBeVisible();
    // The Done the worker has not confirmed is still a draft, unsent.
    expect(screen.getByTestId(`worker-confirm-offline-${done.id}`)).toBeVisible();
    expect(posts).toHaveLength(1);
  }, 30_000);
});

// ------------------------------------------ the board's own saved actions --

describe("duties-11 independent: the board's Done and Skip, and the Dismiss question", () => {
  it("a Done the server refuses keeps the card's title, the animal the title does not name and the due date; the Dismiss question names the duty without 'Recorded without sign-in'", async () => {
    board = [duty(41, LIMP, "2026-12-12", { animal_id: 12, animal_tag: "G-12" })];
    refusals.set(41, { status: 409, detail: "Task is not pending" });
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const user = userEvent.setup();
    await renderTablet();

    await user.click(await screen.findByTestId("complete-41"));
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));
    const refusal = await recordFor(LAKSHMI_HERE, "/api/tasks/41/complete");
    expect(refusal).toMatchObject({
      state: "review", status: 409, origin: "board",
      display: { title: LIMP, dueDate: "2026-12-12", animalTag: "G-12" },
    });

    expect(lineOf(refusal)).toHaveTextContent(`Completed: ${LIMP}`);
    expect(metaOf(refusal)).toHaveTextContent(
      `${interpolate(en["worker.receipts.animal"], { tag: "G-12" })} · Due 12 Dec 2026 · ${recordedAt(SIGNED_IN_AGAIN)}`,
    );
    expect(rowOf(refusal)).toHaveTextContent(en["worker.receipts.review"]);
    expect(screen.getByTestId(`worker-receipt-detail-${refusal.id}`)).toHaveTextContent("E409 · Task is not pending");
    // Saved on the board by the signed-in worker: no offline mark, no
    // confirmation question.
    expect(screen.queryByTestId(`worker-receipt-offline-${refusal.id}`)).not.toBeInTheDocument();
    expect(rowOf(refusal)).not.toHaveTextContent(en["worker.receipts.offlineHelp"]);
    expect(rowOf(refusal)).not.toHaveAttribute("data-offline-draft");

    await user.click(screen.getByTestId(`worker-dismiss-review-${refusal.id}`));
    const dialog = screen.getByRole("alertdialog", { name: en["worker.receipts.dismissTitle"] });
    const named = within(dialog).getByTestId("worker-dismiss-review-duty");
    expect(named).toHaveTextContent(`Completed: ${LIMP}`);
    expect(named).toHaveTextContent(interpolate(en["worker.receipts.animal"], { tag: "G-12" }));
    expect(named).toHaveTextContent("Due 12 Dec 2026");
    expect(dialog).toHaveAccessibleDescription(expect.stringContaining(`Completed: ${LIMP}`));
    expect(dialog).not.toHaveTextContent(en["worker.receipts.recordedOffline"]);
    expect(dialog).not.toHaveTextContent(/Duty 41|\{id\}/);
    await user.click(within(dialog).getByTestId("worker-dismiss-review-confirm"));
    await waitFor(async () => expect(await readWorkerOutbox(LAKSHMI_HERE)).toEqual([]));
    expect(posts).toHaveLength(1);
  }, 20_000);

  it("in Telugu, the refused Done's row and its Dismiss question name the duty, the goat and the due date in Telugu words", async () => {
    board = [duty(42, LIMP, "2026-12-12", { animal_id: 12, animal_tag: "G-12" })];
    refusals.set(42, { status: 409, detail: "Task is not pending" });
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const user = userEvent.setup();
    await renderTablet("te");

    await user.click(await screen.findByTestId("complete-42"));
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));
    const refusal = await recordFor(LAKSHMI_HERE, "/api/tasks/42/complete");
    const line = interpolate(teluguOf("worker.receipts.completedLine"), { title: LIMP });
    const goat = interpolate(teluguOf("worker.receipts.animal"), { tag: "G-12" });
    const due = interpolate(teluguOf("worker.receipts.due"), { date: formatDate("2026-12-12", "te") });
    expect(lineOf(refusal)).toHaveTextContent(line);
    expect(metaOf(refusal)).toHaveTextContent(`${goat} · ${due} · ${recordedAt(SIGNED_IN_AGAIN, "te")}`);

    await user.click(screen.getByTestId(`worker-dismiss-review-${refusal.id}`));
    const dialog = screen.getByRole("alertdialog", { name: teluguOf("worker.receipts.dismissTitle") });
    const named = within(dialog).getByTestId("worker-dismiss-review-duty");
    expect(named).toHaveTextContent(line);
    expect(named).toHaveTextContent(goat);
    expect(named).toHaveTextContent(due);
    expect(dialog).toHaveTextContent(teluguOf("worker.receipts.dismissDescription"));
    expect(dialog).not.toHaveTextContent(/Completed|Animal|Due |Recorded|Duty |\{/);
  }, 20_000);

  it("a Skip tapped while the server cannot be reached waits with its label, says Skipped, and is delivered later with only the skip reason and its tap time", async () => {
    board = [duty(51, LIMP, "2026-12-14", { animal_id: 12, animal_tag: "G-12" })];
    reachable = false;
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const user = userEvent.setup();
    await renderTablet();

    await user.click(await screen.findByTestId("skip-51"));
    await waitFor(() => expect(vi.mocked(toast.info)).toHaveBeenCalledWith(en["worker.queuedToast"], expect.anything()));
    const waiting = await recordFor(LAKSHMI_HERE, "/api/tasks/51/skip");
    expect(waiting).toMatchObject({ state: "pending", origin: "board", display: { title: LIMP, animalTag: "G-12" } });
    if ((await screen.findByTestId("worker-receipts-panel")).getAttribute("open") === null) {
      await user.click(screen.getByText(en["worker.receipts.title"]));
    }
    await waitFor(() => expect(lineOf(waiting)).toHaveTextContent(`Skipped: ${LIMP}`));
    expect(rowOf(waiting)).toHaveTextContent(en["worker.receipts.pending"]);
    expect(screen.queryByTestId(`worker-receipt-offline-${waiting.id}`)).not.toBeInTheDocument();

    // The signal returns: the outbox delivers the saved Skip itself.
    reachable = true;
    vi.setSystemTime(SIGNED_IN_AGAIN + 60_000);
    await act(async () => { window.dispatchEvent(new Event("online")); });
    await waitFor(async () => expect(await recordFor(LAKSHMI_HERE, waiting.path)).toMatchObject({ state: "sent" }));
    expect(posts.map((post) => post.key)).toEqual([waiting.idempotencyKey]);
    // duties-02: with the moment of the tap, not of the delivery a minute later.
    expect(JSON.parse(posts[0]!.body)).toEqual({
      reason: en["worker.skipReason"], performed_at: new Date(SIGNED_IN_AGAIN).toISOString(),
    });
    for (const text of [LIMP, "G-12", "board"]) {
      expect(posts[0]!.body, text).not.toContain(text);
      expect(posts[0]!.headers, text).not.toContain(text);
    }
    await waitFor(() => expect(rowOf(waiting)).toHaveTextContent(en["worker.receipts.sent"]));
    expect(lineOf(waiting)).toHaveTextContent(`Skipped: ${LIMP}`);
  }, 20_000);
});

describe("duties-11 independent: the label is the card's own title", () => {
  it("a batch duty's Done keeps the whole title the card showed (batch label, late-pregnant does) and no animal tag", async () => {
    const rest = duty(71, "[Batch #12] Days 1-3: rest", "2026-12-14", {
      title_key: "quarantine_rest",
      title_args: { batch_id: 12, late_pregnant_tags: ["G-1", "G-2"] },
      category: "QUARANTINE",
      auto_generated: true,
      purchase_batch_id: 12,
    });
    board = [rest];
    reachable = false;
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const user = userEvent.setup();
    await renderTablet();

    const card = await screen.findByTestId("worker-duty-71");
    const shown = resolveTaskTitle(rest, "en");
    expect(shown).toContain("[Batch #12]");
    expect(shown).toContain("G-1, G-2");
    expect(card).toHaveTextContent(shown);
    await user.click(within(card).getByTestId("complete-71"));

    await waitFor(async () => expect(await readWorkerOutbox(LAKSHMI_HERE)).toHaveLength(1));
    const saved = await recordFor(LAKSHMI_HERE, "/api/tasks/71/complete");
    expect(saved.display).toEqual({ title: shown, dueDate: "2026-12-14" });
    if ((await screen.findByTestId("worker-receipts-panel")).getAttribute("open") === null) {
      await user.click(screen.getByText(en["worker.receipts.title"]));
    }
    await waitFor(() => expect(lineOf(saved)).toHaveTextContent(`Completed: ${shown}`));
    expect(metaOf(saved)).not.toHaveTextContent(interpolate(en["worker.receipts.animal"], { tag: "G-1" }));
  }, 20_000);

  it("a sent-back duty's Done keeps its title, not the verifier's note the card shows under it", async () => {
    const note = "Trough still dirty - scrub and refill";
    board = [duty(72, TROUGHS, "2026-12-14", { verification_note: note })];
    reachable = false;
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const user = userEvent.setup();
    await renderTablet();

    const card = await screen.findByTestId("worker-duty-72");
    expect(card).toHaveTextContent(note);
    await user.click(within(card).getByTestId("complete-72"));
    await waitFor(async () => expect(await readWorkerOutbox(LAKSHMI_HERE)).toHaveLength(1));
    const saved = await recordFor(LAKSHMI_HERE, "/api/tasks/72/complete");
    expect(saved.display).toEqual({ title: TROUGHS, dueDate: "2026-12-14" });
    expect(JSON.stringify(saved)).not.toContain(note);
  }, 20_000);
});

describe("duties-11 independent: a confirmed draft the server refuses", () => {
  it("keeps its title, Skip and offline mark with the review buttons; Retry resends its own key, and the Dismiss question names the duty", async () => {
    vi.setSystemTime(SKIP_TAPPED);
    const draft = await persistOfflineWorkerDraft("/api/tasks/32/skip", '{"reason":"x"}', LAKSHMI_HERE, {
      display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
    });
    refusals.set(32, { status: 409, detail: "Task is not pending" });
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const user = userEvent.setup();
    await renderTablet();
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));

    await user.click(screen.getByTestId(`worker-confirm-offline-${draft.id}`));
    await waitFor(async () => expect(await recordFor(LAKSHMI_HERE, draft.path)).toMatchObject({
      state: "review", reason: "conflict", status: 409,
    }));
    await waitFor(() => expect(screen.getByTestId(`worker-retry-review-${draft.id}`)).toBeVisible());
    expect(lineOf(draft)).toHaveTextContent(`Skipped: ${TICK_SPRAY}`);
    expect(metaOf(draft)).toHaveTextContent(`Due 13 Dec 2026 · ${recordedAt(SKIP_TAPPED)}`);
    expect(screen.getByTestId(`worker-receipt-offline-${draft.id}`)).toBeVisible();
    expect(screen.getByTestId(`worker-receipt-detail-${draft.id}`)).toHaveTextContent("E409 · Task is not pending");
    // A refusal asks for review, not for the confirmation already given.
    expect(rowOf(draft)).toHaveTextContent(en["worker.receipts.reviewHelp"]);
    expect(rowOf(draft)).not.toHaveTextContent(en["worker.receipts.offlineHelp"]);
    expect(screen.queryByTestId(`worker-confirm-offline-${draft.id}`)).not.toBeInTheDocument();

    // Retry sends the same Skip again with its own key; it is refused again.
    await user.click(screen.getByTestId(`worker-retry-review-${draft.id}`));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts.map((post) => post.key)).toEqual([draft.idempotencyKey, draft.idempotencyKey]);
    expect(posts.every((post) => post.body === '{"reason":"x"}')).toBe(true);
    await waitFor(() => expect(screen.getByTestId(`worker-dismiss-review-${draft.id}`)).toBeEnabled());
    expect(lineOf(draft)).toHaveTextContent(`Skipped: ${TICK_SPRAY}`);
    expect(screen.getByTestId(`worker-receipt-offline-${draft.id}`)).toBeVisible();

    await user.click(screen.getByTestId(`worker-dismiss-review-${draft.id}`));
    const dialog = screen.getByRole("alertdialog", { name: en["worker.receipts.dismissTitle"] });
    const named = within(dialog).getByTestId("worker-dismiss-review-duty");
    expect(named).toHaveTextContent(`Skipped: ${TICK_SPRAY}`);
    expect(named).toHaveTextContent("Due 13 Dec 2026");
    expect(named).toHaveTextContent(recordedAt(SKIP_TAPPED));
    expect(dialog).not.toHaveTextContent(/Duty 32/);
  }, 20_000);
});

// --------------------------------------------- records an older build saved --

describe("duties-11 independent: actions an older build saved", () => {
  it("an old offline draft (the whole saved shift spread into it, no label) is still marked, named by its number, confirmable, and keeps its mark once sent", async () => {
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const oldShift = {
      version: 1, workerName: "Lakshmi", farmName: "Tablet Farm", verifiedAt: SHIFT_START,
      expiresAt: SHIFT_START + 12 * 3_600_000,
      tasks: [{ id: 31, title: TROUGHS, dueDate: "2026-12-14", canComplete: true, canSkip: true }],
    };
    await seed([
      {
        ...oldShift, ...LAKSHMI_HERE, id: "old-draft", path: "/api/tasks/31/complete", method: "POST", body: null,
        idempotencyKey: "old-draft-key", queuedAt: DONE_TAPPED, sequence: 1, state: "review", reason: "offline-untrusted",
      },
      {
        ...LAKSHMI_HERE, id: "old-sent", path: "/api/tasks/77/skip", method: "POST", body: '{"reason":"x"}',
        idempotencyKey: "old-sent-key", queuedAt: SHIFT_START, sequence: 2, state: "sent", settledAt: SHIFT_START + 1_000,
      },
      {
        ...LAKSHMI_HERE, id: "old-import", path: "/api/animals/5/weights", method: "POST", body: "{}",
        idempotencyKey: "old-import", queuedAt: SHIFT_START, sequence: 3, state: "review", reason: "unsupported",
        legacyImported: true,
      },
    ]);
    const user = userEvent.setup();
    await renderTablet();
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));

    const draft = await recordFor(LAKSHMI_HERE, "/api/tasks/31/complete");
    expect(lineOf(draft)).toHaveTextContent("Completed: Duty 31");
    expect(metaOf(draft)).toHaveTextContent(recordedAt(DONE_TAPPED));
    expect(metaOf(draft)).not.toHaveTextContent("Due");
    expect(screen.getByTestId(`worker-receipt-offline-${draft.id}`)).toBeVisible();
    expect(rowOf(draft)).toHaveTextContent(en["worker.receipts.offlineHelp"]);
    const sent = await recordFor(LAKSHMI_HERE, "/api/tasks/77/skip");
    expect(lineOf(sent)).toHaveTextContent("Skipped: Duty 77");
    expect(screen.queryByTestId(`worker-receipt-offline-${sent.id}`)).not.toBeInTheDocument();
    // A request the tablet cannot replay claims neither Done nor Skip.
    const imported = await recordFor(LAKSHMI_HERE, "/api/animals/5/weights");
    expect(lineOf(imported)).not.toHaveTextContent(/Completed|Skipped/);
    expect(rowOf(imported)).not.toHaveAttribute("data-kind");

    await user.click(screen.getByTestId(`worker-confirm-offline-${draft.id}`));
    await waitFor(async () => expect(await recordFor(LAKSHMI_HERE, draft.path)).toMatchObject({ state: "sent" }));
    expect(posts.map(({ path, key, body }) => ({ path, key, body }))).toEqual([
      { path: "/api/tasks/31/complete", key: "old-draft-key", body: "" },
    ]);
    // Neither the old shift's titles nor its names reach the server.
    expect(posts[0]!.headers).not.toContain(TROUGHS);
    expect(posts[0]!.headers).not.toContain("Tablet Farm");
    await waitFor(() => expect(rowOf(draft)).toHaveTextContent(en["worker.receipts.sent"]));
    expect(screen.getByTestId(`worker-receipt-offline-${draft.id}`)).toBeVisible();
  }, 20_000);
});

// --------------------------------------------- the next worker, and the text --

describe("duties-11 independent: labels stay with their own worker and are shown as plain text", () => {
  it("the next worker signing in on the same tablet sees none of Lakshmi's labels", async () => {
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const mine = await persistWorkerOperation("/api/tasks/31/complete", undefined, LAKSHMI_HERE, {
      display: { title: TROUGHS, dueDate: "2026-12-14" },
    });
    await settleWorkerOperation(mine.id, "sent");
    await persistWorkerOperation("/api/tasks/32/skip", '{"reason":"x"}', LAKSHMI_HERE, {
      display: { title: TICK_SPRAY, dueDate: "2026-12-13", animalTag: "G-12" },
    });
    reachable = false;

    signIn(RAVI);
    board = [];
    await renderTablet();
    await screen.findByTestId("end-shift");
    await act(async () => { await Promise.resolve(); });
    expect(await readWorkerOutbox(RAVI_HERE)).toEqual([]);
    expect(document.body).not.toHaveTextContent(TROUGHS);
    expect(document.body).not.toHaveTextContent(TICK_SPRAY);
    expect(document.body).not.toHaveTextContent("G-12");
    expect(screen.queryByTestId("worker-receipts-panel")).not.toBeInTheDocument();
  });

  it("a label that looks like markup or holds placeholders is shown as the text it is, once", async () => {
    vi.setSystemTime(SIGNED_IN_AGAIN);
    const odd = "<img src=x onerror=alert(1)> {title} {id} $& {tag}";
    await seed([{
      ...LAKSHMI_HERE, id: "odd", path: "/api/tasks/61/skip", method: "POST", body: '{"reason":"x"}',
      idempotencyKey: "odd-key", queuedAt: SHIFT_START, sequence: 1, state: "sent", settledAt: SHIFT_START + 1,
      origin: "board", display: { title: odd, dueDate: "2026-12-14", animalTag: "<b>G-12</b>" },
    }]);
    const user = userEvent.setup();
    await renderTablet();
    await user.click(await screen.findByText(en["worker.receipts.title"]));
    const record = await recordFor(LAKSHMI_HERE, "/api/tasks/61/skip");
    await waitFor(() => expect(lineOf(record)).toHaveTextContent(`Skipped: ${odd}`));
    expect(rowOf(record).querySelector("img")).toBeNull();
    expect(rowOf(record).querySelector("b")).toBeNull();
    expect(metaOf(record)).toHaveTextContent(interpolate(en["worker.receipts.animal"], { tag: "<b>G-12</b>" }));
  });

  it("a record whose saved time is unreadable still shows its duty, with no time, and the panel stays up", async () => {
    vi.setSystemTime(SIGNED_IN_AGAIN);
    await seed([{
      ...LAKSHMI_HERE, id: "no-time", path: "/api/tasks/62/complete", method: "POST", body: null,
      idempotencyKey: "no-time-key", queuedAt: "not a time", sequence: 1, state: "sent", settledAt: SHIFT_START,
      origin: "board", display: { title: TROUGHS, dueDate: "2026-12-14" },
    }]);
    const user = userEvent.setup();
    await renderTablet();
    await user.click(await screen.findByText(en["worker.receipts.title"]));
    const record = await recordFor(LAKSHMI_HERE, "/api/tasks/62/complete");
    await waitFor(() => expect(lineOf(record)).toHaveTextContent(`Completed: ${TROUGHS}`));
    expect(metaOf(record)).toHaveTextContent(`Due 14 Dec 2026 · ${interpolate(en["worker.receipts.recordedAt"], { time: "—" })}`);
    expect(screen.getByTestId("end-shift")).toBeInTheDocument();
  });
});
