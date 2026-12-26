/**
 * grp-duties-1 (duties-07 with duties-09), independent tester, round 1: the
 * cleaner's day on the REAL worker shell, board and outbox, against a fake
 * server that keeps each duty's state and every Idempotency-Key it was sent.
 *
 * What must hold on the tablet (product-ux-gaps-3, fe-worker-offline-7):
 * - a duty finished offline never comes back with a live Done or Skip after
 *   the signal returns, whatever read of the board lands first (a read the
 *   tablet asked for while it had no signal is resumed by TanStack the
 *   moment the signal returns, before the outbox has sent anything), and the
 *   board is read again once the saved duties are sent;
 * - a cleaning duty the verifier sent back after this tablet's own Done comes
 *   back with the note and a live Done (that Done's receipt is history), and
 *   the redo is a new action the server accepts;
 * - a saved action that needs checking locks its card until the worker deals
 *   with it in the saved-duties panel (confirm, retry or dismiss), and the
 *   card follows each of those;
 * - the weighing round refused for missing weights keeps its Done, and that
 *   Done resends the refused action's own key (duties-fu-03);
 * - the board is read again after a drain that sent something, whatever
 *   started it, and after the signal returns with nothing saved (the board no
 *   longer reloads itself on reconnect).
 *
 * The clock is the real one: the cards compare when a saved duty was sent
 * with when the board's read started, so a frozen clock would make every
 * send look as old as the read. Dates come from the app's own farmToday(),
 * so a duty due "today" is today's whatever the hour.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import {
  clearWorkerOutboxBackoff,
  persistOfflineWorkerDraft,
  readWorkerOutbox,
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

// One session object for the whole test, as the real AuthProvider keeps it:
// a fresh user object on every render would restart the shell's outbox.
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
const NOTE = "Trough still dirty – scrub and refill";
/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const WEIGHING_DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
const NOT_DUE_DETAIL = "This duty is not due yet";

function duty(id: number, title: string, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: farmToday(), status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-01T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false, ...overrides,
  };
}

/** The server's duties for this worker, by id. */
let duties: Map<number, TaskOut>;
/** Duties whose Done or Skip the server refuses, with its answer. */
let refusals: Map<number, { status: number; detail: string }>;
/** The answer the server stored for each Idempotency-Key it accepted. */
let accepted: Map<string, TaskOut>;
/** What reached the server, in order: "GET" or "POST <id> <action>". */
let log: string[];
/** Every key sent for each duty, in order. */
let keys: Map<number, string[]>;
/** Whether a POST reaches the server (board reads always do). */
let reachable: boolean;
/** navigator.onLine. */
let online: boolean;

function boardBody() {
  const today = farmToday();
  const pending = [...duties.values()].filter((task) => task.status === "PENDING");
  const todayRows = pending.filter((task) => task.due_date === today);
  const overdueRows = pending.filter((task) => task.due_date < today);
  return {
    today: todayRows, overdue: overdueRows, upcoming: [], awaiting: [], completed: [],
    today_total: todayRows.length, today_offset: 0, overdue_total: overdueRows.length,
    overdue_offset: 0, upcoming_total: 0, upcoming_offset: 0, awaiting_total: 0,
    awaiting_offset: 0, active_limit: 200, completed_total: 0, completed_limit: 100,
    completed_offset: 0,
  };
}

/** The Cleaner Manager sends a done duty back with a reason (reject_task). */
function sendBack(id: number, note: string): void {
  const current = duties.get(id);
  if (current === undefined) throw new Error(`no duty ${id}`);
  duties.set(id, {
    ...current, status: "PENDING", verification_note: note, rejected_by_id: 2,
    rejected_at: new Date().toISOString(),
  });
}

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
  duties = new Map([
    [11, duty(11, "Scrub the water troughs")],
    [12, duty(12, "Sweep the kidding pen")],
    [13, duty(13, "Lime the shed floor")],
  ]);
  refusals = new Map();
  accepted = new Map();
  log = [];
  keys = new Map();
  reachable = true;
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
    http.get("/api/tasks", () => {
      log.push("GET");
      return HttpResponse.json(boardBody());
    }),
    http.post("/api/tasks/:id/:action", ({ params, request }) => {
      if (!reachable) return HttpResponse.error();
      const id = Number(params.id);
      const action = String(params.action);
      const key = request.headers.get("Idempotency-Key") ?? "";
      log.push(`POST ${id} ${action}`);
      keys.set(id, [...(keys.get(id) ?? []), key]);
      const replay = accepted.get(key);
      if (replay !== undefined) return HttpResponse.json(replay);
      const current = duties.get(id);
      if (current === undefined) return HttpResponse.json({ detail: "Task not found" }, { status: 404 });
      const refusal = refusals.get(id);
      if (refusal !== undefined) return HttpResponse.json({ detail: refusal.detail }, { status: refusal.status });
      if (current.status !== "PENDING") {
        return HttpResponse.json({ detail: "Task is not pending" }, { status: 409 });
      }
      const next: TaskOut = {
        ...current, status: action === "skip" ? "SKIPPED" : "DONE", verification_note: null,
        rejected_by_id: null, rejected_at: null,
      };
      duties.set(id, next);
      accepted.set(key, next);
      return HttpResponse.json(next);
    }),
  );
});

afterEach(() => {
  // TanStack's online state is module-wide: never leave it offline.
  online = true;
  window.dispatchEvent(new Event("online"));
  setCurrentFarmId(null);
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderTablet(language: Language = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const client = createTestQueryClient();
  const view = renderWithProviders(
    <LanguageProvider>
      <WorkerShell>
        <WorkerBoardPage />
      </WorkerShell>
    </LanguageProvider>,
    client,
  );
  return { ...view, client };
}

async function records(): Promise<WorkerOperation[]> {
  return readWorkerOutbox(SCOPES);
}

/** The signal drops: the tablet knows it, and no POST reaches the server. */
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

/** The worker wakes the tablet: the page becomes visible again, and TanStack
 * reloads the (stale) board, as refetchOnWindowFocus asks. */
async function wakeScreen() {
  await act(async () => { window.dispatchEvent(new Event("visibilitychange")); });
}

async function tapDone(user: ReturnType<typeof userEvent.setup>, id: number) {
  await user.click(await screen.findByTestId(`complete-${id}`));
}

async function completeOffline(user: ReturnType<typeof userEvent.setup>, id: number) {
  const before = vi.mocked(toast.info).mock.calls.length;
  await tapDone(user, id);
  await waitFor(() => expect(vi.mocked(toast.info).mock.calls.length).toBe(before + 1));
}

/** Records every moment a Done or Skip of these duties is on screen and
 * enabled, from now until stop(). */
function watchLiveActions(ids: readonly number[]) {
  const seen = new Set<string>();
  const check = () => {
    for (const id of ids) {
      for (const kind of ["complete", "skip"]) {
        const button = document.querySelector(`[data-testid="${kind}-${id}"]`);
        if (button instanceof HTMLButtonElement && !button.disabled) seen.add(`${kind}-${id}`);
      }
    }
  };
  const observer = new MutationObserver(check);
  observer.observe(document.body, {
    subtree: true, childList: true, attributes: true, attributeFilter: ["disabled"],
  });
  check();
  return {
    stop: () => { check(); observer.disconnect(); return [...seen].sort(); },
  };
}

/** The saved-duties panel the shell shows above the board. Every caller has a
 * saved action needing review, so the panel has opened by itself (duties-10);
 * a tap on its title would close it. */
async function openReceipts(_user: ReturnType<typeof userEvent.setup>, language: Language) {
  const title = await screen.findByText(translate(language, "worker.receipts.title"));
  await waitFor(() => expect(title.closest("details")).toHaveAttribute("open"));
}

describe("grp-duties-1 independent: the board after the signal returns", () => {
  it("a board read asked for while offline (the tablet woke with no signal) never shows a finished duty with a live Done, and the board is read again after the sends", async () => {
    const user = userEvent.setup();
    renderTablet("en");
    await screen.findByTestId("complete-13");

    await loseSignal();
    // The worker wakes the tablet with no signal: TanStack asks for the
    // stale board, and that read waits for the network.
    await wakeScreen();
    await completeOffline(user, 11);
    await completeOffline(user, 12);
    expect((await records()).map((record) => record.state)).toEqual(["pending", "pending"]);

    const watch = watchLiveActions([11, 12]);
    log = [];
    await regainSignal();

    await waitFor(async () => {
      expect((await records()).map((record) => record.state)).toEqual(["sent", "sent"]);
    });
    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
    expect(screen.queryByTestId("worker-duty-12")).not.toBeInTheDocument();
    // At no moment after the signal returned did a finished duty offer Done
    // or Skip (a tap would have saved a second action with a new key).
    expect(watch.stop()).toEqual([]);
    expect(keys.get(11)).toHaveLength(1);
    expect(keys.get(12)).toHaveLength(1);
    // The board was read again after the last saved Done reached the server.
    const lastSend = Math.max(log.lastIndexOf("POST 11 complete"), log.lastIndexOf("POST 12 complete"));
    expect(lastSend).toBeGreaterThan(-1);
    expect(log.lastIndexOf("GET")).toBeGreaterThan(lastSend);
    expect((await records()).filter((record) => record.state === "review")).toEqual([]);
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.getByTestId("complete-13")).toBeEnabled();
  });
});

describe("grp-duties-1 independent: the board reloads after the outbox, on the real shell", () => {
  it("with nothing saved, the board is read once when the signal returns, so a duty added while the tablet was offline appears", async () => {
    renderTablet("en");
    await screen.findByTestId("complete-11");

    await loseSignal();
    // The manager adds a duty on the web app while the tablet has no signal.
    duties.set(15, duty(15, "Refill the mineral licks"));
    log = [];
    await regainSignal();

    expect(await screen.findByTestId("worker-duty-15")).toBeInTheDocument();
    await settle(100);
    // One read: the shell's, after its outbox run (the board's own reload on
    // reconnect is off, and nothing reloads it twice).
    expect(log).toEqual(["GET"]);
  });

  it("a Done saved while the signal was too weak to send is sent by the next outbox run (the tablet coming to the front); only then is the board read, and the card is never live meanwhile", async () => {
    const user = userEvent.setup();
    const { client } = renderTablet("en");
    await screen.findByTestId("complete-11");

    // navigator.onLine stays true, but the POST does not get through.
    reachable = false;
    await completeOffline(user, 11);
    expect((await records()).map((record) => record.state)).toEqual(["pending"]);
    // The board is read again meanwhile and the server still lists the duty:
    // the card is the saved one, locked.
    await act(async () => { await client.refetchQueries({ queryKey: ["/api/tasks"] }); });
    const card = await screen.findByTestId("worker-duty-11");
    await waitFor(() => expect(card).toHaveAttribute("data-outbox-state", "pending"));
    expect(within(card).getByTestId("worker-duty-outbox-11")).toHaveTextContent("Saved on tablet");
    expect(within(card).getByTestId("complete-11")).toBeDisabled();
    expect(within(card).getByTestId("skip-11")).toBeDisabled();

    const watch = watchLiveActions([11]);
    log = [];
    reachable = true;
    // No 'online' event (the tablet never knew it was offline): the outbox's
    // focus run sends the saved Done.
    await act(async () => { window.dispatchEvent(new Event("focus")); });

    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
    await settle(100);
    expect(watch.stop()).toEqual([]);
    expect(log).toEqual(["POST 11 complete", "GET"]);
    expect(keys.get(11)).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("the 30-second poll reloads the board only when its drain sent something", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const user = userEvent.setup();
      renderTablet("en");
      await screen.findByTestId("complete-11");

      // Idle polls: nothing saved, nothing read.
      log = [];
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      await settle(100);
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      await settle(100);
      expect(log).toEqual([]);

      // A Done that could not get through waits; the next poll sends it, and
      // only that poll reloads the board.
      reachable = false;
      await completeOffline(user, 11);
      reachable = true;
      log = [];
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
      await settle(100);
      expect(log).toEqual(["POST 11 complete", "GET"]);

      // The poll after that is idle again.
      log = [];
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      await settle(100);
      expect(log).toEqual([]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a Done refused because someone else already closed the duty: one key, the card leaves after the reload, and the receipt stays for the manager", async () => {
    const user = userEvent.setup();
    renderTablet("en");
    await screen.findByTestId("complete-12");
    // The manager closed it on the web board after the tablet read the board.
    const current = duties.get(12);
    if (current === undefined) throw new Error("no duty 12");
    duties.set(12, { ...current, status: "DONE" });

    await tapDone(user, 12);

    await waitFor(() => expect(screen.queryByTestId("worker-duty-12")).not.toBeInTheDocument());
    expect(new Set(keys.get(12))).toHaveProperty("size", 1);
    await waitFor(async () => {
      expect(await records()).toMatchObject([{ state: "review", reason: "conflict", status: 409 }]);
    });
    expect(await screen.findByText(translate("en", "worker.receipts.reviewCount", { count: 1 })))
      .toBeInTheDocument();
    expect(screen.getByTestId("complete-11")).toBeEnabled();
  });
});

describe("grp-duties-1 independent: a duty the verifier sent back, on the real shell", () => {
  it.each(["en", "te"] as const)(
    "%s: after this tablet's own Done was sent, the sent-back duty comes back with the note and a live Done, and the redo is a new action the server accepts",
    async (language) => {
      const user = userEvent.setup();
      renderTablet(language);
      await tapDone(user, 11);
      await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
      await waitFor(async () => {
        expect((await records()).map((record) => record.state)).toEqual(["sent"]);
      });
      const firstKey = keys.get(11)?.[0];
      expect(firstKey).toEqual(expect.any(String));

      // The Cleaner Manager checks the trough and sends the job back.
      sendBack(11, NOTE);
      // The cleaner wakes the tablet, and the board is read again.
      await wakeScreen();

      const card = await screen.findByTestId("worker-duty-11");
      expect(within(card).getByTestId("sent-back-11")).toHaveTextContent(
        translate(language, "worker.card.sentBackNote", { note: NOTE }),
      );
      expect(within(card).getByTestId("sent-back-badge-11")).toHaveTextContent(
        translate(language, "worker.card.sentBack"),
      );
      // The first Done's receipt is history: this is the duty to redo.
      expect(card).not.toHaveAttribute("data-outbox-state");
      expect(within(card).queryByTestId("worker-duty-outbox-11")).toBeNull();
      expect(within(card).getByTestId("complete-11")).toBeEnabled();
      expect(within(card).getByTestId("skip-11")).toBeEnabled();

      await tapDone(user, 11);

      await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());
      const sent = keys.get(11) ?? [];
      expect(new Set(sent)).toHaveProperty("size", 2);
      expect(sent.at(-1)).not.toBe(firstKey);
      expect(duties.get(11)).toMatchObject({ status: "DONE", verification_note: null });
      await waitFor(async () => {
        expect((await records()).map((record) => record.state)).toEqual(["sent", "sent"]);
      });
      expect(toast.error).not.toHaveBeenCalled();
    },
  );

  it("a Done saved offline and sent back by the verifier soon after the drain: the reloaded board shows the note and a live Done, never the old Done's 'Sent'", async () => {
    const user = userEvent.setup();
    renderTablet("en");
    await screen.findByTestId("complete-11");
    await loseSignal();
    await completeOffline(user, 11);

    await regainSignal();
    await waitFor(async () => {
      expect((await records()).map((record) => record.state)).toEqual(["sent"]);
    });
    await waitFor(() => expect(screen.queryByTestId("worker-duty-11")).not.toBeInTheDocument());

    sendBack(11, NOTE);
    await wakeScreen();

    const card = await screen.findByTestId("worker-duty-11");
    expect(within(card).getByTestId("sent-back-11")).toHaveTextContent(`Sent back: ${NOTE}`);
    expect(card).not.toHaveAttribute("data-outbox-state");
    expect(within(card).getByTestId("complete-11")).toBeEnabled();
  });
});

describe("grp-duties-1 independent: a saved action that needs checking, on the real shell", () => {
  it("te: an offline draft locks its card as needing checking until the worker confirms it; then that one action is sent and the duty leaves the board", async () => {
    await persistOfflineWorkerDraft("/api/tasks/12/complete", undefined, SCOPES);
    const user = userEvent.setup();
    renderTablet("te");

    const card = await screen.findByTestId("worker-duty-12");
    await waitFor(() => expect(card).toHaveAttribute("data-outbox-state", "review"));
    expect(within(card).getByTestId("worker-duty-outbox-12")).toHaveTextContent(
      translate("te", "worker.card.needsReview"),
    );
    expect(within(card).getByTestId("complete-12")).toBeDisabled();
    expect(within(card).getByTestId("skip-12")).toBeDisabled();
    fireEvent.click(within(card).getByTestId("complete-12"));
    fireEvent.click(within(card).getByTestId("skip-12"));
    await settle();
    expect(log.filter((entry) => entry.startsWith("POST"))).toEqual([]);
    const [draft] = await records();
    expect(await records()).toHaveLength(1);

    await openReceipts(user, "te");
    await user.click(screen.getByTestId(`worker-confirm-offline-${draft.id}`));

    await waitFor(() => expect(screen.queryByTestId("worker-duty-12")).not.toBeInTheDocument());
    expect(keys.get(12)?.length).toBeGreaterThanOrEqual(1);
    expect(new Set(keys.get(12))).toEqual(new Set([draft.idempotencyKey]));
    expect(log.lastIndexOf("GET")).toBeGreaterThan(log.indexOf("POST 12 complete"));
    await waitFor(async () => expect(await records()).toMatchObject([{ state: "sent" }]));
  });

  it("a saved Done the server refused while the duty stays open locks its card; dismissing the receipt frees the card, and the next Done is a new action", async () => {
    const user = userEvent.setup();
    renderTablet("en");
    await screen.findByTestId("complete-12");
    await loseSignal();
    await completeOffline(user, 12);
    refusals.set(12, { status: 409, detail: NOT_DUE_DETAIL });

    const watch = watchLiveActions([12]);
    await regainSignal();
    await waitFor(async () => {
      expect(await records()).toMatchObject([{ state: "review", reason: "conflict", status: 409 }]);
    });
    await waitFor(() => {
      expect(screen.getByTestId("worker-duty-12")).toHaveAttribute("data-outbox-state", "review");
    });
    const card = screen.getByTestId("worker-duty-12");
    expect(within(card).getByTestId("worker-duty-outbox-12")).toHaveTextContent("Needs checking");
    expect(within(card).getByTestId("complete-12")).toBeDisabled();
    expect(within(card).getByTestId("skip-12")).toBeDisabled();
    expect(watch.stop()).toEqual([]);
    const [refused] = await records();

    // The worker checks with the manager and dismisses the receipt.
    await openReceipts(user, "en");
    await user.click(screen.getByTestId(`worker-dismiss-review-${refused.id}`));
    await user.click(screen.getByTestId("worker-dismiss-review-confirm"));
    await waitFor(() => expect(screen.getByTestId("complete-12")).toBeEnabled());
    expect(screen.getByTestId("worker-duty-12")).not.toHaveAttribute("data-outbox-state");
    expect(await records()).toEqual([]);

    // Now due, the duty takes a fresh Done.
    refusals.delete(12);
    await tapDone(user, 12);
    await waitFor(() => expect(screen.queryByTestId("worker-duty-12")).not.toBeInTheDocument());
    const sent = keys.get(12) ?? [];
    expect(sent[0]).toBe(refused.idempotencyKey);
    expect(sent.at(-1)).not.toBe(refused.idempotencyKey);
    expect(duties.get(12)?.status).toBe("DONE");
  });

  it("retrying the refused Done from the panel sends the same key once the server takes it, and the duty leaves the board", async () => {
    const user = userEvent.setup();
    renderTablet("en");
    await screen.findByTestId("complete-12");
    await loseSignal();
    await completeOffline(user, 12);
    refusals.set(12, { status: 409, detail: NOT_DUE_DETAIL });
    await regainSignal();
    await waitFor(() => {
      expect(screen.getByTestId("worker-duty-12")).toHaveAttribute("data-outbox-state", "review");
    });
    const [refused] = await records();

    refusals.delete(12);
    await openReceipts(user, "en");
    await user.click(screen.getByTestId(`worker-retry-review-${refused.id}`));

    await waitFor(() => expect(screen.queryByTestId("worker-duty-12")).not.toBeInTheDocument());
    expect(new Set(keys.get(12))).toEqual(new Set([refused.idempotencyKey]));
    await waitFor(async () => expect(await records()).toMatchObject([{ state: "sent" }]));
    expect(duties.get(12)?.status).toBe("DONE");
  });

  it("the weighing round refused for missing weights keeps its Done after the drain, and that Done resends the refused action's own key once the weights are in (duties-fu-03)", async () => {
    duties.set(14, duty(14, "Monthly weighing round — record weights; grow-out buckets first", {
      category: "WEIGHING", auto_generated: true,
    }));
    const user = userEvent.setup();
    renderTablet("en");
    await screen.findByTestId("complete-14");
    await loseSignal();
    await completeOffline(user, 14);
    refusals.set(14, { status: 409, detail: WEIGHING_DETAIL });

    await regainSignal();
    await waitFor(async () => {
      expect(await records()).toMatchObject([
        { state: "review", reason: "conflict", status: 409, detail: WEIGHING_DETAIL },
      ]);
    });
    await waitFor(() => {
      expect(screen.getByTestId("worker-duty-14")).toHaveAttribute("data-outbox-state", "review");
    });
    const [refused] = await records();
    expect(screen.getByTestId("worker-duty-outbox-14")).toHaveTextContent("Needs checking");
    expect(screen.getByTestId("complete-14")).toBeEnabled();

    // The manager enters the weigh sheet; the Mover taps Done again.
    refusals.delete(14);
    await tapDone(user, 14);

    await waitFor(() => expect(screen.queryByTestId("worker-duty-14")).not.toBeInTheDocument());
    expect(new Set(keys.get(14))).toEqual(new Set([refused.idempotencyKey]));
    const saved = await records();
    expect(saved).toHaveLength(1);
    expect(saved[0]).toMatchObject({ state: "sent", idempotencyKey: refused.idempotencyKey });
    expect(duties.get(14)?.status).toBe("DONE");
  });
});
