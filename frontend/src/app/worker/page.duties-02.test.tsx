/**
 * duties-02 (x-time-money-units-4, fe-worker-offline-10) on the worker board: a
 * Done or Skip carries the moment the worker tapped it (`performed_at`), saved
 * with the action before the first request. With signal it reaches the server
 * at once; without, the outbox sends it later and the server still dates the
 * work at the tap. A second tap on a duty whose Done is already saved sends
 * that saved action, with its own moment and key, never a new one.
 */

import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { clearWorkerOutboxBackoff, drainWorkerOutbox, readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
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

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: { id: 7, email: "mover@farm.in", name: "Ramesh", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

const SCOPES = { actorScope: "7", farmScope: "3" };
/** 18:00 in Nizamabad on 14 Dec 2026: the Mover weans D-204's kids. */
const EVENING = new Date("2026-12-14T12:30:00.000Z");
/** 08:10 the next morning, when the signal is back. */
const NEXT_MORNING = new Date("2026-12-15T02:40:00.000Z");
/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const WEIGHING_DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";

function duty(id: number, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id, title: `Duty ${id}`, title_key: null, title_args: {}, due_date: "2026-12-14", status: "PENDING",
    category: "OTHER", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-01T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false, animal_tag: null,
    ...overrides,
  };
}

const WEANING = duty(21, {
  title: "Wean the kids of D-204", category: "WEANING", auto_generated: true,
  animal_id: 204, animal_tag: "D-204",
});
/** A weaning duty has no Skip (it is the only way out of recovery); this one has. */
const BUNKS = duty(31, { title: "Clean the feed bunks", category: "FEED" });
const WEIGHING = duty(61, {
  title: "Monthly weighing round — record weights; grow-out buckets first",
  title_key: "monthly_weighing_round", title_args: { due_date: "2026-12-14" },
  category: "WEIGHING", auto_generated: true,
});

let board: TaskOut[];
/** How the server answers a Done or Skip right now. */
let answer: (path: string) => Response;
let posts: Array<{ path: string; key: string | null; body: unknown }>;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(EVENING);
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.info).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  clearWorkerOutboxBackoff();
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  board = [WEANING, BUNKS, WEIGHING];
  posts = [];
  answer = (path) => HttpResponse.json({ ...duty(Number(path.split("/")[3])), status: "DONE" });
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete", "animals.view", "animals.weight"]),
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "mover@farm.in", name: "Ramesh", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    http.get("/api/tasks", () => HttpResponse.json({
      today: board, overdue: [], upcoming: [], awaiting: [], completed: [],
      today_total: board.length, today_offset: 0, overdue_total: 0, overdue_offset: 0,
    })),
    http.post("/api/tasks/:id/:kind", async ({ request }) => {
      const path = new URL(request.url).pathname;
      const text = await request.text();
      posts.push({ path, key: request.headers.get("Idempotency-Key"), body: text === "" ? null : JSON.parse(text) });
      return answer(path);
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  setCurrentFarmId(null);
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
});

function renderBoard(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const queryClient = createTestQueryClient();
  renderWithProviders(<LanguageProvider><WorkerBoardPage /></LanguageProvider>, queryClient);
  return queryClient;
}

describe("duties-02: the board sends the moment of the tap", () => {
  it("an online Done carries the moment it was tapped", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard();

    await user.click(await screen.findByTestId("complete-21"));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      path: "/api/tasks/21/complete", body: { performed_at: EVENING.toISOString() },
    });
    const [saved] = await readWorkerOutbox(SCOPES);
    expect(saved).toMatchObject({ idempotencyKey: posts[0]!.key, body: JSON.stringify({ performed_at: EVENING.toISOString() }) });
  });

  it("an online Skip carries its reason, in the tablet's language, and the moment it was tapped", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard("te");

    await user.click(await screen.findByTestId("skip-31"));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      path: "/api/tasks/31/skip",
      body: { reason: translate("te", "worker.skipReason"), performed_at: EVENING.toISOString() },
    });
  });

  it("a Done tapped with no signal is saved with the tap's moment and sent with it the next morning", async () => {
    answer = () => HttpResponse.error();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard();

    await user.click(await screen.findByTestId("complete-21"));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(translate("en", "worker.queuedToast"), scoped("task:21")));
    const [saved] = await readWorkerOutbox(SCOPES);
    expect(saved).toMatchObject({ state: "pending", body: JSON.stringify({ performed_at: EVENING.toISOString() }) });

    // The signal is back the next morning; the outbox sends the saved Done.
    vi.setSystemTime(NEXT_MORNING);
    answer = (path) => HttpResponse.json({ ...duty(Number(path.split("/")[3])), status: "DONE" });
    posts = [];
    await act(async () => { await drainWorkerOutbox(SCOPES); });

    expect(posts).toEqual([{
      path: "/api/tasks/21/complete", key: saved!.idempotencyKey, body: { performed_at: EVENING.toISOString() },
    }]);
  });

  it("tapping Done again the next morning sends the Done saved the evening before: its moment and its key", async () => {
    answer = () => HttpResponse.json({ detail: "Service unavailable" }, { status: 503 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const queryClient = renderBoard();
    await user.click(await screen.findByTestId("complete-21"));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(translate("en", "worker.queuedToast"), scoped("task:21")));
    const firstKey = posts[0]!.key;

    // Next morning the board is read again and the duty still shows (the
    // saved Done has not reached the server); the Mover taps Done again.
    vi.setSystemTime(NEXT_MORNING);
    answer = (path) => HttpResponse.json({ ...duty(Number(path.split("/")[3])), status: "DONE" });
    await act(async () => { await queryClient.invalidateQueries(); });
    await waitFor(() => expect(screen.getByTestId("complete-21")).toBeEnabled());
    await user.click(screen.getByTestId("complete-21"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(translate("en", "worker.completedToast"), scoped("task:21")));
    expect(posts.map(({ key, body }) => ({ key, body }))).toEqual([
      { key: firstKey, body: { performed_at: EVENING.toISOString() } },
      { key: firstKey, body: { performed_at: EVENING.toISOString() } },
    ]);
    expect(await readWorkerOutbox(SCOPES)).toEqual([
      expect.objectContaining({ idempotencyKey: firstKey, state: "sent" }),
    ]);
  });

  it("the weighing round's Done tapped again once the sheet is entered resends the first Done: its moment and key", async () => {
    answer = () => HttpResponse.json({ detail: WEIGHING_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard();
    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(translate("en", "worker.weighingNeedsWeights"), scoped("task:61")));
    const firstKey = posts[0]!.key;

    // The manager enters the weigh sheet; the Mover taps Done again later.
    vi.setSystemTime(NEXT_MORNING);
    answer = (path) => HttpResponse.json({ ...duty(Number(path.split("/")[3])), status: "DONE" });
    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(translate("en", "worker.completedToast"), scoped("task:61")));
    expect(posts.map(({ key, body }) => ({ key, body }))).toEqual([
      { key: firstKey, body: { performed_at: EVENING.toISOString() } },
      { key: firstKey, body: { performed_at: EVENING.toISOString() } },
    ]);
  });
});
