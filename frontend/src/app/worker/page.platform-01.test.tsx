/**
 * platform-01 on the worker tablet: a Done refused by the write limit stays
 * saved on the tablet and goes later.
 *
 * Past 1,000 keyed saves in a week the server used to refuse every save of
 * that PIN with 409 STANDING_QUOTA_CONFLICT, and the board turned each Done
 * into a "needs review" receipt with "A limit for this farm is full" — so
 * nothing synced and the worker had nothing to clear. The limit is now a
 * write rate answered with 429 (reason TOO_MANY_SAVES, Retry-After): the
 * board keeps the Done pending with its key, says it is saved and will be
 * sent, shows no error and leaves no review receipt.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { clearWorkerOutboxBackoff, readWorkerOutbox } from "@/lib/worker-outbox";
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
    user: { id: 7, email: "crew@farm.in", name: "Ramesh", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

const TODAY = new Date().toISOString().slice(0, 10);

const DUTY = {
  id: 71,
  title: "Clean the kid pen",
  title_key: null,
  title_args: null,
  due_date: TODAY,
  category: "CLEANING",
  status: "PENDING",
  priority: null,
  notes: null,
  animal_id: null,
  animal_tag: null,
  assigned_role_id: 2,
  assigned_user_id: null,
  assigned_role_name: "Worker",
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
  created_at: "2026-12-12T00:30:00Z",
  updated_at: "2026-12-12T00:30:00Z",
};

const BOARD = {
  today: [DUTY],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 1, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

const sent: Array<string | null> = [];

beforeEach(() => {
  sent.length = 0;
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.info).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  clearWorkerOutboxBackoff();
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "crew@farm.in", name: "Ramesh", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    http.get("/api/tasks", () => HttpResponse.json(BOARD)),
    http.post("/api/tasks/:id/complete", ({ request }) => {
      sent.push(request.headers.get("Idempotency-Key"));
      return HttpResponse.json(
        {
          detail:
            "This account made more than 2000 protected saves on this farm in the last hour; nothing was saved — retry in 12 minutes",
          code: "RATE_LIMITED",
          reason: "TOO_MANY_SAVES",
          params: { minutes: 12 },
        },
        { status: 429, headers: { "Retry-After": "690" } },
      );
    }),
  );
});

afterEach(() => {
  clearWorkerOutboxBackoff();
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

describe("a Done refused by the write limit (platform-01)", () => {
  it.each(["te", "en"] as const)(
    "stays saved on the tablet with its key, never a review receipt or an error (%s)",
    async (language) => {
      const user = userEvent.setup();
      renderBoardIn(language);
      await user.click(await screen.findByTestId("complete-71"));

      await waitFor(() =>
        expect(toast.info).toHaveBeenCalledWith(translate(language, "worker.queuedToast"), scoped("task")),
      );
      expect(toast.error).not.toHaveBeenCalled();
      const saved = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
      expect(saved).toHaveLength(1);
      expect(saved[0]).toMatchObject({ path: "/api/tasks/71/complete", state: "pending" });
      expect(saved[0].reason).toBeUndefined();
      expect(saved[0].status).toBeUndefined();
      // Every send of this Done carried the one key the tablet saved for it.
      expect(sent.length).toBeGreaterThanOrEqual(1);
      expect(new Set(sent)).toEqual(new Set([saved[0].idempotencyKey]));
    },
  );
});
