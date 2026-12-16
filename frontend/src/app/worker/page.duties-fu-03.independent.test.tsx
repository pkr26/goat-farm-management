/**
 * duties-fu-03, independent tester: the worker tablet's answer to a weighing
 * round refused because no weight is recorded yet (409, backend api/tasks.py
 * WEIGHING_NEEDS_WEIGHTS_DETAIL).
 *
 * Scenario (December weigh day, 06:15 in Nizamabad): the Animal Mover weighs
 * the growers, writes the weights on the paper sheet and taps Done. The
 * server refuses it. The tablet must tell him to give the sheet to the
 * manager and, once the weights are entered, to tap Done again. These tests
 * follow that whole path, including the second Done the sentence promises.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import en from "@/lib/i18n/en";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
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

/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
/** 06:15 in Nizamabad on the December weigh day. */
const NOW = new Date("2026-12-07T00:45:00Z");
const TODAY = "2026-12-07";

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

function boardOf(tasks: Record<string, unknown>[]): Record<string, unknown> {
  return {
    today: tasks,
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    totals: { today: tasks.length, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
  };
}

let board: Record<string, unknown>;
/** Whether the manager has entered the weigh sheet on the web app yet. */
let weightsEntered: boolean;
let completeCalls: { id: string; key: string | null }[];
let skipCalls: number;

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
  board = boardOf([weighingRound()]);
  weightsEntered = false;
  completeCalls = [];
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
    http.get("/api/tasks", () => HttpResponse.json(board)),
    http.post("/api/tasks/:id/complete", ({ params, request }) => {
      const id = String(params.id);
      completeCalls.push({ id, key: request.headers.get("Idempotency-Key") });
      if (id === "61" && !weightsEntered) {
        return HttpResponse.json({ detail: DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
      }
      const task = (board.today as Record<string, unknown>[]).find((row) => String(row.id) === id);
      return HttpResponse.json({ ...task, status: "DONE", completed_at: NOW.toISOString() });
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

function renderBoardIn(language: Language) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

function errorMessages(): string[] {
  return vi.mocked(toast.error).mock.calls.map(([message]) => String(message));
}

describe("duties-fu-03 independent: the tablet's weighing-round refusal", () => {
  it.each(["en", "te"] as const)(
    "%s: the sentence names the weigh sheet and the manager, never animal pages or Skip",
    (language) => {
      const sentence = translate(language, "worker.weighingNeedsWeights");
      // It is a real sentence in this language, not a key or the web wording.
      expect(sentence).not.toBe("worker.weighingNeedsWeights");
      expect(sentence).not.toBe(translate(language, "serverErrors.weighingNeedsWeights"));
      // The Done button's own label is the one it quotes.
      expect(sentence).toContain(translate(language, "worker.complete"));
      // It never tells the Mover to skip (the tablet's Skip records only a
      // fixed reason and takes the round off every board).
      expect(sentence).not.toContain(translate(language, "worker.skip"));
      expect(sentence).not.toContain(translate(language, "animalDetail.actions.recordWeight"));
      if (language === "te") {
        // Telugu-first surface: no English words in the Telugu sentence.
        expect(sentence).not.toMatch(/[A-Za-z]/);
        expect(sentence).toContain("మేనేజర్‌కు");
      } else {
        expect(sentence.toLowerCase()).not.toContain("skip");
        expect(sentence).toContain("weigh sheet");
        expect(sentence).toContain("manager");
      }
    },
  );

  it("the English sentence is the specified one, word for word", () => {
    expect(en["worker.weighingNeedsWeights"]).toBe(
      "No weights are recorded for this round yet. Give the weigh sheet to the manager; after the weights are entered, tap Done again. If nobody could weigh, tell the manager.",
    );
  });

  it.each(["en", "te"] as const)(
    "%s: Done on the round with no weights shows the tablet sentence on the round's own scope",
    async (language) => {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBoardIn(language);

      await user.click(await screen.findByTestId("complete-61"));

      const sentence = translate(language, "worker.weighingNeedsWeights");
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence, scoped("task:61")));
      expect(errorMessages()).toEqual([sentence]);
      for (const message of errorMessages()) {
        expect(message).not.toContain("open each animal");
        expect(message).not.toContain("Record weight");
      }
      expect(toast.success).not.toHaveBeenCalled();
      expect(toast.info).not.toHaveBeenCalled();
      expect(skipCalls).toBe(0);
      // The round is back on the board, not struck through as done.
      expect(await screen.findByTestId("complete-61")).toBeEnabled();
      expect(screen.getByTestId("skip-61")).toBeEnabled();
    },
  );

  it.each(["en", "te"] as const)(
    "%s: after the manager enters the sheet, Done on the tablet closes the round as the sentence promises",
    async (language) => {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBoardIn(language);

      await user.click(await screen.findByTestId("complete-61"));
      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          translate(language, "worker.weighingNeedsWeights"),
          scoped("task:61"),
        ),
      );
      expect(await screen.findByTestId("complete-61")).toBeEnabled();

      // The manager records the weights from the sheet on the web app.
      weightsEntered = true;
      vi.mocked(toast.error).mockClear();

      // "after the weights are entered, tap Done again"
      await user.click(screen.getByTestId("complete-61"));

      await waitFor(() =>
        expect(
          vi.mocked(toast.success).mock.calls.length + vi.mocked(toast.error).mock.calls.length,
        ).toBeGreaterThan(0),
      );
      // The first refusal left a review receipt for this Done; the second tap
      // must still reach the server, not stop at "Needs review — kept on this
      // tablet", or the sentence's "tap Done again" cannot be followed.
      expect(errorMessages()).toEqual([]);
      expect(completeCalls.filter((call) => call.id === "61")).toHaveLength(2);
      expect(toast.success).toHaveBeenCalledWith(
        translate(language, "worker.completedToast"),
        scoped("task:61"),
      );
      expect(skipCalls).toBe(0);
    },
  );

  it("a refusal on one duty does not change how another duty on the board completes", async () => {
    board = boardOf([
      weighingRound(),
      weighingRound({
        id: 70,
        title: "Clean the kid pen",
        title_key: null,
        title_args: {},
        category: "CLEANING",
        auto_generated: false,
      }),
    ]);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("te");

    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        translate("te", "worker.weighingNeedsWeights"),
        scoped("task:61"),
      ),
    );
    await user.click(await screen.findByTestId("complete-70"));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        translate("te", "worker.completedToast"),
        scoped("task:70"),
      ),
    );
    // Only the weighing round got the tablet sentence, once.
    expect(errorMessages()).toEqual([translate("te", "worker.weighingNeedsWeights")]);
  });

  it.each([
    ["the same words with a trailing full stop", `${DETAIL}.`],
    ["the web board's own sentence", en["serverErrors.weighingNeedsWeights"]],
    ["only the first half of the detail", "Record the weights first (animal page › Record weight)"],
  ])("%s is not taken for the weighing refusal", async (_label, detail) => {
    server.use(
      http.post("/api/tasks/:id/complete", () =>
        HttpResponse.json({ detail, code: "LIFECYCLE_CONFLICT" }, { status: 409 }),
      ),
    );
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("en");

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(errorMessages()).not.toContain(translate("en", "worker.weighingNeedsWeights"));
    expect(errorMessages()).toEqual([translate("en", "worker.unknownError", { code: "E409" })]);
  });

  it("a Done that cannot reach the server is saved to send, not answered with the weighing sentence", async () => {
    server.use(http.post("/api/tasks/:id/complete", () => HttpResponse.error()));
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("te");

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.info).toHaveBeenCalledWith(translate("te", "worker.queuedToast"), scoped("task:61")),
    );
    expect(errorMessages()).not.toContain(translate("te", "worker.weighingNeedsWeights"));
  });
});

/* ------------------------------------------------------------------------ */
/* Round 2: the second Done retries the refused Done's review receipt.      */
/* ------------------------------------------------------------------------ */

const ROUND_PATH = "/api/tasks/61/complete";

async function outbox() {
  return import("@/lib/worker-outbox");
}

/** A weighing refusal left in the outbox by the background replay (the drain
 *  settles a 409 with the server's detail), not by a tap on this board. */
async function seedWeighingReceipt(
  scopes: { actorScope: string; farmScope: string },
  key: string,
  detail = DETAIL,
) {
  const { persistWorkerOperation, settleWorkerOperation } = await outbox();
  const operation = await persistWorkerOperation(ROUND_PATH, undefined, scopes, { key });
  await settleWorkerOperation(operation.id, "review", "conflict", 409, detail);
  return operation;
}

async function receiptsOf(actorScope: string, farmScope = "3") {
  const { readWorkerOutbox } = await outbox();
  return readWorkerOutbox({ actorScope, farmScope });
}

describe("duties-fu-03 independent, round 2: Done again after the weighing refusal", () => {
  it.each(["en", "te"] as const)(
    "%s: a refusal the background replay saved is resent with ITS key once the sheet is entered",
    async (language) => {
      await seedWeighingReceipt({ actorScope: "7", farmScope: "3" }, "drained-done-K");
      weightsEntered = true;
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBoardIn(language);

      await user.click(await screen.findByTestId("complete-61"));

      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(
          translate(language, "worker.completedToast"),
          scoped("task:61"),
        ),
      );
      expect(errorMessages()).toEqual([]);
      expect(completeCalls).toEqual([{ id: "61", key: "drained-done-K" }]);
      const receipts = await receiptsOf("7");
      expect(receipts).toHaveLength(1);
      expect(receipts[0]).toMatchObject({
        state: "sent",
        idempotencyKey: "drained-done-K",
        path: ROUND_PATH,
      });
      expect(receipts[0].detail).toBeUndefined();
      expect(skipCalls).toBe(0);
    },
  );

  it.each(["en", "te"] as const)(
    "%s: the manager closed the round on the web meanwhile: the retried Done says 'not pending', and a third Done waits for review",
    async (language) => {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBoardIn(language);
      await user.click(await screen.findByTestId("complete-61"));
      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          translate(language, "worker.weighingNeedsWeights"),
          scoped("task:61"),
        ),
      );
      const firstKey = completeCalls[0]?.key;
      expect(firstKey).toEqual(expect.any(String));

      // The manager entered the sheet and closed the round himself (duties-03),
      // but this tablet's board has not refreshed yet.
      server.use(
        http.post("/api/tasks/:id/complete", ({ params, request }) => {
          completeCalls.push({ id: String(params.id), key: request.headers.get("Idempotency-Key") });
          return HttpResponse.json(
            { detail: "Task is not pending", code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          );
        }),
      );
      vi.mocked(toast.error).mockClear();
      await user.click(await screen.findByTestId("complete-61"));

      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          translate(language, "serverErrors.taskNotPending"),
          scoped("task:61"),
        ),
      );
      expect(errorMessages()).toEqual([translate(language, "serverErrors.taskNotPending")]);
      expect(completeCalls.map((call) => call.key)).toEqual([firstKey, firstKey]);
      let receipts = await receiptsOf("7");
      expect(receipts).toHaveLength(1);
      expect(receipts[0]).toMatchObject({
        state: "review",
        reason: "conflict",
        status: 409,
        detail: "Task is not pending",
        idempotencyKey: firstKey,
      });

      // That receipt is not the weighing refusal: a third Done is not resent.
      vi.mocked(toast.error).mockClear();
      await user.click(await screen.findByTestId("complete-61"));
      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          translate(language, "worker.receipts.review"),
          scoped("task:61"),
        ),
      );
      expect(completeCalls).toHaveLength(2);
      receipts = await receiptsOf("7");
      expect(receipts).toHaveLength(1);
      expect(receipts[0]).toMatchObject({ state: "review", detail: "Task is not pending" });
      expect(skipCalls).toBe(0);
    },
  );

  it("the retried Done refused as no longer this worker's duty is kept for review, not resent again", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("te");
    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        translate("te", "worker.weighingNeedsWeights"),
        scoped("task:61"),
      ),
    );
    server.use(
      http.post("/api/tasks/:id/complete", ({ params, request }) => {
        completeCalls.push({ id: String(params.id), key: request.headers.get("Idempotency-Key") });
        return HttpResponse.json({ detail: "This duty is not assigned to you" }, { status: 403 });
      }),
    );
    vi.mocked(toast.error).mockClear();

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        translate("te", "serverErrors.notAssigned"),
        scoped("task:61"),
      ),
    );
    expect(completeCalls).toHaveLength(2);
    expect(completeCalls[1]?.key).toBe(completeCalls[0]?.key);
    const receipts = await receiptsOf("7");
    expect(receipts).toHaveLength(1);
    expect(receipts[0]).toMatchObject({ state: "review", reason: "rejected", status: 403 });
  });

  it("another worker's weighing refusal on the shared tablet is left alone: this worker's Done is his own, with a fresh key", async () => {
    await seedWeighingReceipt({ actorScope: "8", farmScope: "3" }, "other-worker-K");
    weightsEntered = true;
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("te");

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        translate("te", "worker.completedToast"),
        scoped("task:61"),
      ),
    );
    expect(completeCalls).toHaveLength(1);
    expect(completeCalls[0]?.key).toEqual(expect.any(String));
    expect(completeCalls[0]?.key).not.toBe("other-worker-K");
    const others = await receiptsOf("8");
    expect(others).toHaveLength(1);
    expect(others[0]).toMatchObject({
      state: "review",
      status: 409,
      detail: DETAIL,
      idempotencyKey: "other-worker-K",
    });
    const mine = await receiptsOf("7");
    expect(mine).toHaveLength(1);
    expect(mine[0]).toMatchObject({ state: "sent" });
  });

  it("a weighing refusal saved under another farm is never resent from this farm's board", async () => {
    await seedWeighingReceipt({ actorScope: "7", farmScope: "4" }, "other-farm-K");
    weightsEntered = true;
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("en");

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        translate("en", "worker.completedToast"),
        scoped("task:61"),
      ),
    );
    expect(completeCalls).toHaveLength(1);
    expect(completeCalls[0]?.key).not.toBe("other-farm-K");
    const otherFarm = await receiptsOf("7", "4");
    expect(otherFarm).toHaveLength(1);
    expect(otherFarm[0]).toMatchObject({ state: "review", idempotencyKey: "other-farm-K" });
  });

  it("a saved Skip refusal on the round never turns a Done into a resend of that Skip", async () => {
    const { persistWorkerOperation, settleWorkerOperation } = await outbox();
    const skip = await persistWorkerOperation(
      "/api/tasks/61/skip",
      JSON.stringify({ reason: translate("en", "worker.skipReason") }),
      { actorScope: "7", farmScope: "3" },
      { key: "skip-K" },
    );
    await settleWorkerOperation(skip.id, "review", "conflict", 409, DETAIL);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("en");

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        translate("en", "worker.weighingNeedsWeights"),
        scoped("task:61"),
      ),
    );
    expect(skipCalls).toBe(0);
    expect(completeCalls).toHaveLength(1);
    expect(completeCalls[0]?.key).not.toBe("skip-K");
    const receipts = await receiptsOf("7");
    const skipReceipt = receipts.find((item) => item.path === "/api/tasks/61/skip");
    expect(skipReceipt).toMatchObject({ state: "review", idempotencyKey: "skip-K" });
  });
});
