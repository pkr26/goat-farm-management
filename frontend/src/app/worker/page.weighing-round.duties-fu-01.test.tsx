/**
 * duties-fu-01 on the worker tablet: the Animal Mover taps Done on the
 * monthly weighing round before any weight is recorded. The server refuses
 * it (409, backend api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL); the card
 * must come back open, not struck through as done, and the toast must tell
 * him in his language what to do, not "refresh and try again". Since
 * duties-fu-03 that is the tablet's own sentence (worker.weighingNeedsWeights:
 * give the weigh sheet to the manager), not the web board's "open each animal"
 * (page.weighing-round.duties-fu-03.test.tsx covers it in full).
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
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

const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
/** 06:15 in Nizamabad on the December weigh day (tests-fu-01: a pinned clock). */
const NOW = new Date("2026-12-07T00:45:00Z");
const TODAY = "2026-12-07";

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
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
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

describe("a bare Done on the weighing round (duties-fu-01)", () => {
  it.each(["te", "en"] as const)(
    "is refused with the hand-the-sheet-to-the-manager instruction and leaves the round open (%s)",
    async (language) => {
      const user = userEvent.setup();
      renderBoardIn(language);

      await user.click(await screen.findByTestId("complete-61"));

      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          translate(language, "worker.weighingNeedsWeights"),
          scoped("task"),
        ),
      );
      expect(vi.mocked(toast.error).mock.calls.map(([message]) => message)).not.toContain(
        translate(language, "serverErrors.weighingNeedsWeights"),
      );
      // ui-bug-02-fu: the toast now carries its scope; check the message alone.
      expect(vi.mocked(toast.error).mock.calls.map(([message]) => message)).not.toContain(
        translate(language, "serverErrors.lifecycleConflict"),
      );
      expect(toast.success).not.toHaveBeenCalled();
      // The optimistic DONE is rolled back: the round is still open to work.
      expect(await screen.findByTestId("complete-61")).toBeEnabled();
      expect(screen.getByTestId("skip-61")).toBeEnabled();
    },
  );
});
