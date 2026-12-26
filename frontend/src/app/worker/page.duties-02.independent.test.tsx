/**
 * duties-02 independent verification (round 1), the worker board.
 *
 * The board saves each Done or Skip with the moment of the tap before the
 * first request, and a second tap on a duty whose action is already saved
 * sends THAT saved action (its body and its key), never a new one. These
 * cases aim at what the implementer's own page tests leave open:
 *
 * - a Done an older build saved (no body) is what the next tap sends: no
 *   time is added, the same key, so the server dates it on arrival as it
 *   always did and its replay fingerprint is unchanged;
 * - a Skip saved with no signal in Telugu, then tapped again the next
 *   morning on a tablet reopened in English, sends the saved Skip: its
 *   Telugu reason, its evening moment and its key (before duties-02 the
 *   language change made a second, different action);
 * - an offline draft of the duty refuses the board's tap in either language
 *   and nothing is sent: the draft waits for its worker's confirmation.
 */

import { act, cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import {
  clearWorkerOutboxBackoff,
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  workerActionBody,
} from "@/lib/worker-outbox";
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
/** 18:00 in Nizamabad on 14 Dec 2026. */
const EVENING = new Date("2026-12-14T12:30:00.000Z");
/** 08:10 the next morning. */
const NEXT_MORNING = new Date("2026-12-15T02:40:00.000Z");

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
const BUNKS = duty(31, { title: "Clean the feed bunks", category: "FEED" });

let answer: (path: string) => Response;
let posts: Array<{ path: string; key: string | null; body: string; contentType: string | null }>;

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
  posts = [];
  answer = (path) => HttpResponse.json({ ...duty(Number(path.split("/")[3])), status: "DONE" });
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete", "animals.view"]),
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "mover@farm.in", name: "Ramesh", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [WEANING, BUNKS], overdue: [], upcoming: [], awaiting: [], completed: [],
      today_total: 2, today_offset: 0, overdue_total: 0, overdue_offset: 0,
    })),
    http.post("/api/tasks/:id/:kind", async ({ request }) => {
      const path = new URL(request.url).pathname;
      posts.push({
        path,
        key: request.headers.get("Idempotency-Key"),
        body: await request.text(),
        contentType: request.headers.get("Content-Type"),
      });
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

function renderBoard(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const queryClient = createTestQueryClient();
  renderWithProviders(<LanguageProvider><WorkerBoardPage /></LanguageProvider>, queryClient);
  return queryClient;
}

describe("duties-02 on the worker board (independent round 1)", () => {
  it("a Done an older build saved with no body is what the next tap sends: no time, its own key", async () => {
    const legacy = await persistWorkerOperation("/api/tasks/21/complete", undefined, SCOPES, { key: "legacy-done" });
    vi.setSystemTime(NEXT_MORNING);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard("en");

    await user.click(await screen.findByTestId("complete-21"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      translate("en", "worker.completedToast"), scoped("task:21"),
    ));
    expect(posts.map(({ path, key, body }) => ({ path, key, body }))).toEqual([
      { path: "/api/tasks/21/complete", key: "legacy-done", body: "" },
    ]);
    expect(await readWorkerOutbox(SCOPES)).toEqual([
      expect.objectContaining({ id: legacy.id, state: "sent", body: null }),
    ]);
  });

  it("a Skip saved in Telugu with no signal is what a second tap sends the next morning in English", async () => {
    answer = () => HttpResponse.json({ detail: "Service unavailable" }, { status: 503 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard("te");
    await user.click(await screen.findByTestId("skip-31"));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(translate("te", "worker.queuedToast"), scoped("task:31")));
    const [saved] = await readWorkerOutbox(SCOPES);
    const teBody = JSON.stringify({ reason: translate("te", "worker.skipReason"), performed_at: EVENING.toISOString() });
    expect(saved).toMatchObject({ path: "/api/tasks/31/skip", state: "pending", body: teBody });

    // The tablet is reopened the next morning in English; the duty still
    // shows (the saved Skip has not reached the server) and is tapped again.
    cleanup();
    vi.setSystemTime(NEXT_MORNING);
    answer = (path) => HttpResponse.json({ ...duty(Number(path.split("/")[3])), status: "SKIPPED" });
    renderBoard("en");
    await user.click(await screen.findByTestId("skip-31"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(translate("en", "worker.skippedToast"), scoped("task:31")));
    const skips = posts.filter((post) => post.path === "/api/tasks/31/skip");
    expect(skips.map(({ key, body }) => ({ key, body }))).toEqual([
      { key: saved!.idempotencyKey, body: teBody },
      { key: saved!.idempotencyKey, body: teBody },
    ]);
    expect(skips.every((post) => post.contentType?.startsWith("application/json"))).toBe(true);
    expect(await readWorkerOutbox(SCOPES)).toEqual([
      expect.objectContaining({ id: saved!.id, state: "sent", body: teBody }),
    ]);
  });

  it.each(["en", "te"] as const)(
    "%s: an offline draft of the duty refuses the board's Done and nothing is sent",
    async (language) => {
      await persistOfflineWorkerDraft("/api/tasks/21/complete", workerActionBody("complete", EVENING), SCOPES);
      vi.setSystemTime(NEXT_MORNING);
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBoard(language);

      await user.click(await screen.findByTestId("complete-21"));

      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
        translate(language, "worker.receipts.review"), scoped("task:21"),
      ));
      await act(async () => { await Promise.resolve(); });
      expect(posts).toEqual([]);
      expect(await readWorkerOutbox(SCOPES)).toEqual([
        expect.objectContaining({
          path: "/api/tasks/21/complete", state: "review", reason: "offline-untrusted",
          body: JSON.stringify({ performed_at: EVENING.toISOString() }),
        }),
      ]);
    },
  );
});
