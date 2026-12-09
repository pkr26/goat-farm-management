/**
 * frontend-02, independent tester: the worker tablet never toasts the
 * server's English and never says "refresh and try again" for a refusal it
 * cannot explain; the sentences it can explain stay.
 *
 * The implementer's suite covers an unknown 409. These cases cover the other
 * definitive 4xx answers a duty action can get (a code-less 404, a coded
 * 422, a terminal-animal 409 and a reason-carrying 409), and the review
 * receipt's bound on the stored detail.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { MAX_RECEIPT_DETAIL, readWorkerOutbox } from "@/lib/worker-outbox";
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

const TODAY = "2026-12-06";

const DUTY = {
  id: 71,
  title: "Move G-7 to MALE_KIDS",
  title_key: null,
  title_args: null,
  due_date: TODAY,
  category: "BUCKET_MOVE",
  status: "PENDING",
  priority: null,
  notes: null,
  animal_id: 7,
  animal_tag: "G-7",
  assigned_role_id: 2,
  assigned_user_id: null,
  assigned_role_name: "Animal Mover",
  breeding_record_id: null,
  purchase_batch_id: null,
  recurring_series_id: null,
  recur_days: null,
  auto_generated: false,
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
  created_at: "2026-12-06T00:30:00Z",
  updated_at: "2026-12-06T00:30:00Z",
};

const BOARD = {
  today: [DUTY],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 1, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

function answerComplete(status: number, body: Record<string, unknown>) {
  server.use(http.post("/api/tasks/:id/complete", () => HttpResponse.json(body, { status })));
}

beforeEach(() => {
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.info).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete", "animals.view", "animals.move"]),
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "mover@farm.in", name: "Ramesh", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    http.get("/api/tasks", () => HttpResponse.json(BOARD)),
  );
});

afterEach(() => {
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

async function completeAndReadToast(language: "en" | "te"): Promise<string[]> {
  const user = userEvent.setup();
  renderBoardIn(language);
  await user.click(await screen.findByTestId("complete-71"));
  await waitFor(() => expect(toast.error).toHaveBeenCalled());
  return vi.mocked(toast.error).mock.calls.map(([message]) => String(message));
}

describe.each(["te", "en"] as const)("definitive refusals on the tablet (%s)", (language) => {
  it("a code-less 404 is the localized sentence with E404, never the English", async () => {
    answerComplete(404, { detail: "Task not found" });
    const messages = await completeAndReadToast(language);
    expect(messages).toEqual([translate(language, "worker.unknownError", { code: "E404" })]);
    expect(vi.mocked(toast.error)).toHaveBeenCalledWith(
      translate(language, "worker.unknownError", { code: "E404" }),
      scoped("task"),
    );
  });

  it("a coded 422 keeps the localized validation sentence", async () => {
    answerComplete(422, { detail: "skip reason is too long", code: "VALIDATION_ERROR" });
    const messages = await completeAndReadToast(language);
    expect(messages).toEqual([translate(language, "serverErrors.validationRejected")]);
  });

  it("a terminal animal's 409 says it is already sold, not E409", async () => {
    answerComplete(409, { detail: "G-7 is already sold.", code: "LIFECYCLE_CONFLICT" });
    const messages = await completeAndReadToast(language);
    expect(messages).toEqual([translate(language, "serverErrors.alreadyTerminal")]);
  });

  it("a 409 with a known reason says the reason", async () => {
    answerComplete(409, {
      detail: "G-7 has a recorded movement restriction or disease hold",
      code: "LIFECYCLE_CONFLICT",
      reason: "MOVEMENT_RESTRICTED",
    });
    const messages = await completeAndReadToast(language);
    expect(messages).toEqual([translate(language, "serverErrors.movementRestricted")]);
    expect(messages.join(" ")).not.toContain("G-7 has a recorded");
  });
});

describe("the review receipt's copy of the server's words", () => {
  it("is bounded, so a huge body cannot fill the tablet's store", async () => {
    const long = `Refused: ${"x".repeat(2000)}`;
    answerComplete(409, { detail: long, code: "LIFECYCLE_CONFLICT" });
    const messages = await completeAndReadToast("te");
    expect(messages).toEqual([translate("te", "worker.unknownError", { code: "E409" })]);

    await waitFor(async () => {
      const receipts = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
      expect(receipts).toHaveLength(1);
      expect(receipts[0]?.state).toBe("review");
      expect(receipts[0]?.detail).toBe(long.slice(0, MAX_RECEIPT_DETAIL));
    });
  });
});
