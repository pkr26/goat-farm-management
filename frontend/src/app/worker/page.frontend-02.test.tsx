/**
 * frontend-02 (UI-025) on the worker tablet: a refusal the board has no
 * sentence for used to toast the server's English detail on the Telugu-first
 * board, or "refresh and try again" for a coded 409. It now toasts the
 * localized "Not saved — tell the manager (E409)" sentence; the raw detail is
 * kept on the review receipt for the manager and is never toasted.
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

const DETAIL = "Weaning is blocked by an active movement hold on this kid";
const TODAY = new Date().toISOString().slice(0, 10);

const WEIGHING_ROUND = {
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
  created_at: "2026-11-28T00:30:00Z",
  updated_at: "2026-11-28T00:30:00Z",
};

const BOARD = {
  today: [WEIGHING_ROUND],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 1, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

beforeEach(() => {
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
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
    http.get("/api/tasks", () => HttpResponse.json(BOARD)),
    http.post("/api/tasks/:id/complete", () =>
      HttpResponse.json({ detail: DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 }),
    ),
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

describe("a refusal the board has no sentence for (frontend-02)", () => {
  it.each(["te", "en"] as const)(
    "toasts the localized sentence with E409, never the English detail (%s)",
    async (language) => {
      const user = userEvent.setup();
      renderBoardIn(language);
      await user.click(await screen.findByTestId("complete-61"));

      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          translate(language, "worker.unknownError", { code: "E409" }),
          scoped("task"),
        ),
      );
      const messages = vi.mocked(toast.error).mock.calls.map(([message]) => String(message));
      expect(messages.some((message) => message.includes(DETAIL))).toBe(false);
      expect(messages).not.toContain(translate(language, "serverErrors.lifecycleConflict"));
      // The card comes back open.
      expect(await screen.findByTestId("complete-61")).toBeEnabled();
    },
  );

  it("keeps the raw detail and status on the review receipt", async () => {
    const user = userEvent.setup();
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
});
