/**
 * duties-fu-03 on the worker tablet: at 06:00 on weigh day the Animal Mover
 * weighs the growers, writes the weights on the paper sheet and taps Done on
 * the monthly weighing round. The server refuses it (409, backend api/tasks.py
 * WEIGHING_NEEDS_WEIGHTS_DETAIL) because no weight is recorded yet.
 *
 * The web board's sentence (serverErrors.weighingNeedsWeights) tells the
 * reader to open each animal and use Record weight, or to skip the round. The
 * tablet has no animal pages, and its Skip is one tap with a fixed reason that
 * takes the round off every board, so the sheet is never entered. The tablet
 * instead tells him to give the weigh sheet to the manager and tap Done again
 * once the weights are entered.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { readWorkerOutbox } from "@/lib/worker-outbox";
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

const EN_SENTENCE =
  "No weights are recorded for this round yet. Give the weigh sheet to the manager; after the weights are entered, tap Done again. If nobody could weigh, tell the manager.";
const TE_SENTENCE =
  "ఈ రౌండ్‌కు ఇంకా బరువులు నమోదు కాలేదు. బరువుల కాగితాన్ని మేనేజర్‌కు ఇవ్వండి; బరువులు నమోదు అయిన తర్వాత మళ్లీ ‘పూర్తయింది’ నొక్కండి. ఎవరూ తూకం వేయలేకపోతే, మేనేజర్‌కు చెప్పండి.";

function weighingRound(overrides: Record<string, unknown> = {}) {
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

let board: Record<string, unknown>;
let completeBodies: number;
let skipCalls: number;

function boardWith(task: Record<string, unknown>) {
  return {
    today: [task],
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    totals: { today: 1, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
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
  board = boardWith(weighingRound());
  completeBodies = 0;
  skipCalls = 0;
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete", "animals.view", "animals.weight"]),
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "mover@farm.in", name: "Ramesh", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    http.get("/api/tasks", () => HttpResponse.json(board)),
    http.post("/api/tasks/:id/complete", () => {
      completeBodies += 1;
      return HttpResponse.json({ detail: DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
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

function renderBoardIn(language: "en" | "te") {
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

describe("the tablet's answer to a weighing round refused for missing weights (duties-fu-03)", () => {
  it("is the specified sentence in both languages, quoting the Done button's own label", () => {
    expect(translate("en", "worker.weighingNeedsWeights")).toBe(EN_SENTENCE);
    expect(translate("te", "worker.weighingNeedsWeights")).toBe(TE_SENTENCE);
    expect(EN_SENTENCE).toContain(`tap ${translate("en", "worker.complete")} again`);
    expect(TE_SENTENCE).toContain(`‘${translate("te", "worker.complete")}’ నొక్కండి`);
    // The web board keeps its own sentence, where animal pages exist.
    expect(translate("en", "serverErrors.weighingNeedsWeights")).toContain("Record weight");
  });

  it.each([
    ["en", EN_SENTENCE],
    ["te", TE_SENTENCE],
  ] as const)(
    "%s: says to hand the weigh sheet to the manager, never to open animal pages or skip",
    async (language, sentence) => {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderBoardIn(language);

      await user.click(await screen.findByTestId("complete-61"));

      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence, scoped("task:61")));
      const messages = errorMessages();
      expect(messages).toEqual([sentence]);
      for (const message of messages) {
        expect(message).not.toContain("Record weight");
        expect(message).not.toContain("open each animal");
        expect(message).not.toContain(translate(language, "serverErrors.weighingNeedsWeights"));
        expect(message).not.toContain(translate(language, "animalDetail.actions.recordWeight"));
        expect(message).not.toContain(DETAIL);
      }
      expect(messages).not.toContain(translate(language, "serverErrors.lifecycleConflict"));
      expect(messages).not.toContain(translate(language, "worker.unknownError", { code: "E409" }));
      expect(toast.success).not.toHaveBeenCalled();
      expect(completeBodies).toBe(1);
      expect(skipCalls).toBe(0);
      // The optimistic DONE is rolled back: Done can be tapped again once the
      // manager has entered the sheet.
      expect(await screen.findByTestId("complete-61")).toBeEnabled();
    },
  );

  it("answers a manual herd-level weighing duty the same way", async () => {
    board = boardWith(weighingRound({
      id: 62,
      title: "Weigh the growers before the morning feed",
      title_key: null,
      title_args: {},
      auto_generated: false,
    }));
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("te");

    await user.click(await screen.findByTestId("complete-62"));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(TE_SENTENCE, scoped("task:62")));
  });

  it("keeps the server's own words on the review receipt for the manager", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("te");
    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());

    await waitFor(async () => {
      const receipts = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
      expect(receipts).toHaveLength(1);
      expect(receipts[0]).toMatchObject({
        state: "review",
        reason: "conflict",
        status: 409,
        detail: DETAIL,
      });
    });
  });

  it("leaves any other refusal to the shared worker mapping", async () => {
    server.use(
      http.post("/api/tasks/:id/complete", () =>
        HttpResponse.json({ detail: "Task is not pending", code: "LIFECYCLE_CONFLICT" }, { status: 409 }),
      ),
    );
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("en");

    await user.click(await screen.findByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        translate("en", "serverErrors.taskNotPending"),
        scoped("task:61"),
      ),
    );
    expect(errorMessages()).not.toContain(EN_SENTENCE);
  });
});

/**
 * The sentence says "after the weights are entered, tap Done again", so that
 * Done must reach the server. The first refusal is kept as a review receipt,
 * and a receipt makes the outbox refuse a fresh Done on the same duty; for
 * this one refusal, Done on the card retries the saved Done itself, with its
 * original Idempotency-Key (the backend's same-key test proves that key
 * succeeds once a weight exists).
 */
describe("Done again on the tablet after the weighing refusal (duties-fu-03)", () => {
  let keys: (string | null)[];
  let weightsEntered: boolean;

  beforeEach(() => {
    keys = [];
    weightsEntered = false;
    server.use(
      http.post("/api/tasks/:id/complete", ({ request }) => {
        keys.push(request.headers.get("Idempotency-Key"));
        if (!weightsEntered) {
          return HttpResponse.json({ detail: DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
        }
        return HttpResponse.json({ ...weighingRound(), status: "DONE", completed_at: NOW.toISOString() });
      }),
    );
  });

  async function refusedOnce(language: "en" | "te", sentence: string) {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn(language);
    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence, scoped("task:61")));
    expect(await screen.findByTestId("complete-61")).toBeEnabled();
    return user;
  }

  it.each([
    ["en", EN_SENTENCE],
    ["te", TE_SENTENCE],
  ] as const)(
    "%s: once the manager has entered the sheet, Done resends the saved Done with its key and closes the round",
    async (language, sentence) => {
      const user = await refusedOnce(language, sentence);
      weightsEntered = true;

      await user.click(screen.getByTestId("complete-61"));

      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(
          translate(language, "worker.completedToast"),
          scoped("task:61"),
        ),
      );
      expect(errorMessages()).toEqual([sentence]);
      expect(errorMessages()).not.toContain(translate(language, "worker.receipts.review"));
      expect(keys).toHaveLength(2);
      expect(keys[0]).toEqual(expect.any(String));
      expect(keys[1]).toBe(keys[0]);
      expect(skipCalls).toBe(0);
      await waitFor(async () => {
        const receipts = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
        expect(receipts).toHaveLength(1);
        expect(receipts[0]).toMatchObject({ state: "sent", idempotencyKey: keys[0] });
      });
    },
  );

  it("Done again before the sheet is entered says the same sentence and keeps one receipt", async () => {
    const user = await refusedOnce("te", TE_SENTENCE);

    await user.click(screen.getByTestId("complete-61"));

    await waitFor(() => expect(errorMessages()).toEqual([TE_SENTENCE, TE_SENTENCE]));
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
    expect(toast.success).not.toHaveBeenCalled();
    expect(await screen.findByTestId("complete-61")).toBeEnabled();
    await waitFor(async () => {
      const receipts = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
      expect(receipts).toHaveLength(1);
      expect(receipts[0]).toMatchObject({
        state: "review", reason: "conflict", status: 409, detail: DETAIL, idempotencyKey: keys[0],
      });
    });
  });

  it("Done again with no signal saves the retried Done to send later with its key", async () => {
    const user = await refusedOnce("te", TE_SENTENCE);
    server.use(http.post("/api/tasks/:id/complete", () => HttpResponse.error()));

    await user.click(screen.getByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.info).toHaveBeenCalledWith(translate("te", "worker.queuedToast"), scoped("task:61")),
    );
    const receipts = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
    expect(receipts).toHaveLength(1);
    expect(receipts[0]).toMatchObject({ state: "pending", idempotencyKey: keys[0] });
    expect(receipts[0].detail).toBeUndefined();
  });

  it("any other refusal still keeps a fresh Done for review and sends nothing", async () => {
    server.use(
      http.post("/api/tasks/:id/complete", ({ request }) => {
        keys.push(request.headers.get("Idempotency-Key"));
        return HttpResponse.json({ detail: "Task is not pending", code: "LIFECYCLE_CONFLICT" }, { status: 409 });
      }),
    );
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoardIn("en");
    await user.click(await screen.findByTestId("complete-61"));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(translate("en", "serverErrors.taskNotPending"), scoped("task:61")),
    );
    expect(await screen.findByTestId("complete-61")).toBeEnabled();

    await user.click(screen.getByTestId("complete-61"));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(translate("en", "worker.receipts.review"), scoped("task:61")),
    );
    expect(keys).toHaveLength(1);
    const receipts = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
    expect(receipts).toHaveLength(1);
    expect(receipts[0]).toMatchObject({ state: "review", detail: "Task is not pending" });
  });
});
