/**
 * duties-fu-03, independent tester, round 3: the weigh-day refusal on the
 * REAL worker shell.
 *
 * The board tests mount the duty board alone. On the tablet the board sits
 * inside WorkerShell, whose outbox worker (startWorkerOutbox) replays every
 * pending saved action whenever the outbox changes. The second Done retries
 * the refused Done's review receipt, which puts it back to pending and so
 * wakes that replay too: the shell and the board can both send it. These
 * tests follow the Mover's weigh day through both, and a receipt refused
 * days ago (last week's weigh day, entered late) that must not be treated as
 * a stale, unauthorised write once the Mover taps Done again.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import {
  persistWorkerOperation,
  readWorkerOutbox,
  settleWorkerOperation,
  type WorkerOperation,
} from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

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

/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
/** 06:15 in Nizamabad on the December weigh day. */
const NOW = new Date("2026-12-07T00:45:00Z");
const TODAY = "2026-12-07";
/** Last week's weigh day: the Mover's Done was refused then, and the sheet
 *  was entered only now (more than the outbox's 72-hour review window). */
const LAST_WEEK = new Date("2026-12-03T00:45:00Z");
const ROUND_PATH = "/api/tasks/61/complete";
const SCOPES = { actorScope: "7", farmScope: "3" };

type Language = "en" | "te";

function weighingRound(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 61,
    title: "Monthly weighing round — record weights; grow-out buckets first",
    title_key: "monthly_weighing_round",
    title_args: { due_date: TODAY },
    due_date: TODAY,
    category: "WEIGHING",
    status: "PENDING",
    priority: null,
    notes: null,
    animal_id: null,
    animal_tag: null,
    assigned_role_id: 2,
    assigned_user_id: null,
    assigned_role_name: "Animal Mover",
    breeding_record_id: null,
    purchase_batch_id: null,
    recurring_series_id: null,
    recur_days: null,
    auto_generated: true,
    action_url: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    rejected_by_id: null,
    rejected_at: null,
    skip_reason: null,
    skipped_by_id: null,
    skipped_at: null,
    created_at: "2026-12-07T00:30:00Z",
    updated_at: "2026-12-07T00:30:00Z",
    ...overrides,
  };
}

let round: Record<string, unknown>;
/** Whether the manager has entered the weigh sheet on the web app yet. */
let weightsEntered: boolean;
/** Whether the tablet has a signal. */
let online: boolean;
let roundClosed: boolean;
let completeKeys: (string | null)[];
let skipCalls: number;

function board(): Record<string, unknown> {
  const pending = roundClosed ? [] : [round];
  const overdue = round.due_date === TODAY ? [] : pending;
  const today = round.due_date === TODAY ? pending : [];
  return {
    today,
    overdue,
    upcoming: [],
    awaiting: [],
    completed: [],
    totals: { today: today.length, overdue: overdue.length, upcoming: 0, awaiting: 0, completed: 0 },
  };
}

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
  round = weighingRound();
  weightsEntered = false;
  online = true;
  roundClosed = false;
  completeKeys = [];
  skipCalls = 0;
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "mover@farm.in", name: "Ramesh", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([
        { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
      ]),
    ),
    http.get("/api/tasks", () => HttpResponse.json(board())),
    http.post("/api/tasks/:id/complete", ({ request }) => {
      if (!online) return HttpResponse.error();
      completeKeys.push(request.headers.get("Idempotency-Key"));
      if (!weightsEntered) {
        return HttpResponse.json({ detail: DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
      }
      // The server serialises one key: a second send of the same key replays.
      roundClosed = true;
      return HttpResponse.json({ ...round, status: "DONE", completed_at: NOW.toISOString() });
    }),
    http.post("/api/tasks/:id/skip", () => {
      skipCalls += 1;
      return HttpResponse.json({ detail: "unexpected" }, { status: 500 });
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

function renderTabletIn(language: Language) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerShell>
        <WorkerBoardPage />
      </WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

function errorMessages(): string[] {
  return vi.mocked(toast.error).mock.calls.map(([message]) => String(message));
}

async function receipts(): Promise<WorkerOperation[]> {
  return readWorkerOutbox(SCOPES);
}

/** A weighing refusal saved on last week's weigh day. */
async function seedLastWeeksRefusal(key: string): Promise<void> {
  vi.setSystemTime(LAST_WEEK);
  const operation = await persistWorkerOperation(ROUND_PATH, undefined, SCOPES, { key });
  await settleWorkerOperation(operation.id, "review", "conflict", 409, DETAIL);
  vi.setSystemTime(NOW);
  round = weighingRound({ due_date: "2026-12-03", title_args: { due_date: "2026-12-03" } });
}

describe("duties-fu-03 independent, round 3: the weigh day on the real worker shell", () => {
  it.each(["en", "te"] as const)(
    "%s: refused, then Done again after the sheet is entered closes the round with the first key, with the shell's replay running",
    async (language) => {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderTabletIn(language);

      await user.click(await screen.findByTestId("complete-61"));
      const sentence = translate(language, "worker.weighingNeedsWeights");
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence, scoped("task:61")));
      // The shell's replay may also have sent the saved Done: it answers
      // silently, so the Mover reads the tablet sentence once.
      await waitFor(async () => {
        const saved = await receipts();
        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ state: "review", status: 409, detail: DETAIL });
      });
      expect(errorMessages()).toEqual([sentence]);
      const firstKey = completeKeys[0];
      expect(firstKey).toEqual(expect.any(String));
      expect(new Set(completeKeys)).toEqual(new Set([firstKey]));
      // The header counts the refusal as needing review until it is retried.
      expect(
        await screen.findByText(translate(language, "worker.receipts.reviewCount", { count: 1 })),
      ).toBeInTheDocument();

      // The manager enters the sheet on the web app; the Mover taps Done again.
      weightsEntered = true;
      vi.mocked(toast.error).mockClear();
      await user.click(await screen.findByTestId("complete-61"));

      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(
          translate(language, "worker.completedToast"),
          scoped("task:61"),
        ),
      );
      await waitFor(async () => {
        const saved = await receipts();
        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ state: "sent", idempotencyKey: firstKey });
      });
      expect(errorMessages()).toEqual([]);
      expect(errorMessages()).not.toContain(translate(language, "worker.receipts.review"));
      // Every send, by the board or by the shell's replay, carried the
      // refused Done's own key: one logical action, never a second Done.
      expect(completeKeys.length).toBeGreaterThanOrEqual(2);
      expect(new Set(completeKeys)).toEqual(new Set([firstKey]));
      await waitFor(() =>
        expect(
          screen.queryByText(translate(language, "worker.receipts.reviewCount", { count: 1 })),
        ).toBeNull(),
      );
      expect(skipCalls).toBe(0);
    },
  );

  it.each(["en", "te"] as const)(
    "%s: a refusal saved on last week's weigh day is resent with its key and accepted, not set aside as stale",
    async (language) => {
      await seedLastWeeksRefusal("last-week-K");
      weightsEntered = true;
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderTabletIn(language);

      await user.click(await screen.findByTestId("complete-61"));

      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(
          translate(language, "worker.completedToast"),
          scoped("task:61"),
        ),
      );
      await waitFor(async () => {
        const saved = await receipts();
        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ state: "sent", idempotencyKey: "last-week-K" });
      });
      expect(errorMessages()).toEqual([]);
      expect(new Set(completeKeys)).toEqual(new Set(["last-week-K"]));
      expect(skipCalls).toBe(0);
    },
  );

  it("te: last week's refusal retried with no signal waits with its key and is sent when the signal returns, not marked stale", async () => {
    await seedLastWeeksRefusal("last-week-offline-K");
    online = false;
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderTabletIn("te");

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.info).toHaveBeenCalledWith(translate("te", "worker.queuedToast"), scoped("task:61")),
    );
    let saved = await receipts();
    expect(saved).toHaveLength(1);
    expect(saved[0]).toMatchObject({
      state: "pending",
      idempotencyKey: "last-week-offline-K",
    });
    expect(saved[0].lastRetriedAt).toBe(NOW.getTime());
    expect(errorMessages()).toEqual([]);

    // Two hours later the signal returns and the manager has entered the sheet.
    vi.setSystemTime(new Date(NOW.getTime() + 2 * 60 * 60 * 1000));
    weightsEntered = true;
    online = true;
    window.dispatchEvent(new Event("online"));

    await waitFor(async () => {
      saved = await receipts();
      expect(saved).toHaveLength(1);
      expect(saved[0]).toMatchObject({ state: "sent", idempotencyKey: "last-week-offline-K" });
    });
    expect(saved[0].reason).toBeUndefined();
    expect(completeKeys).toEqual(["last-week-offline-K"]);
    expect(errorMessages()).toEqual([]);
    expect(skipCalls).toBe(0);
  });

  it("en: Done again before the sheet is entered keeps one review receipt, with the shell's replay running", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderTabletIn("en");
    const sentence = translate("en", "worker.weighingNeedsWeights");

    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence, scoped("task:61")));
    await waitFor(async () => expect((await receipts())[0]?.state).toBe("review"));
    vi.mocked(toast.error).mockClear();

    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence, scoped("task:61")));
    await waitFor(async () => {
      const saved = await receipts();
      expect(saved).toHaveLength(1);
      expect(saved[0]).toMatchObject({ state: "review", status: 409, detail: DETAIL });
    });
    expect(errorMessages()).toEqual([sentence]);
    expect(new Set(completeKeys).size).toBe(1);
    expect(skipCalls).toBe(0);
  });
});
