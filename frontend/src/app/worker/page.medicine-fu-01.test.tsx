/**
 * medicine-fu-01 (F09) on the tablet: a tick recheck duty is a form duty, so
 * its card offers only 'Record the tick count', a link to its check's page
 * that returns to the board (no Done, no Skip, no 'Record a treatment'); the
 * external-parasite check and the re-treat duty keep Done and 'Record a
 * treatment', with the hint to count 5 goats' ticks first.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() } }));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title: `Duty ${id}`,
    title_key: null,
    title_args: {},
    due_date: today(),
    status: "PENDING",
    category: "OTHER",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 4,
    assigned_user_id: null,
    recur_days: null,
    recurring_series_id: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2026-12-01T00:30:00Z",
    created_by_id: null,
    action_url: null,
    requires_form: false,
    ...overrides,
  };
}

const RECHECK = duty(51, {
  title: "Tick recheck",
  title_key: "tick_recheck",
  title_args: { tags: ["T-1"], more: 0, counted: true, from_date: today(), to_date: today(), check_id: 4, bucket: "FOUNDATION" },
  category: "SPRAYING",
  requires_form: true,
  action_url: "/health/tick-checks/4",
  treatment_record_url: null,
});
const CHECK = duty(52, {
  title: "External parasite check",
  title_key: "ectoparasite_check_round",
  title_args: { month: "February", year: 2027 },
  category: "SPRAYING",
  treatment_record_url: "/health/new?create=1&type=TREATMENT",
});
const RETREAT = duty(53, {
  title: "Re-treat the pen",
  title_key: "tick_retreat",
  title_args: { failed: ["deltamethrin"], date: today(), next: "AMITRAZ", check_id: 4, bucket: "FOUNDATION" },
  category: "SPRAYING",
  treatment_record_url: "/health/new?create=1&type=TREATMENT",
});
// medicine-fu-01 repair: a quarantine batch's tick duties name the batch in
// title_args and carry no purchase_batch_id (no step of its protocol); the
// batch's protocol duty carries the link.
const BATCH_RECHECK = duty(61, {
  title: "Tick recheck (batch #12)",
  title_key: "tick_recheck",
  title_args: { tags: ["B12-01"], more: 0, counted: true, from_date: today(), to_date: today(), check_id: 9, batch: 12 },
  category: "SPRAYING",
  requires_form: true,
  action_url: "/health/tick-checks/9",
  treatment_record_url: null,
});
const BATCH_RETREAT = duty(62, {
  title: "Re-treat batch #12",
  title_key: "tick_retreat",
  title_args: { failed: ["cypermethrin"], date: today(), next: "AMITRAZ", check_id: 9, batch: 12 },
  category: "SPRAYING",
  treatment_record_url: "/health/new?create=1&type=TREATMENT",
});
const PROTOCOL = duty(63, {
  title: "[Batch #12] Days 1-3: rest",
  title_key: "quarantine_rest",
  title_args: { batch_id: 12, day: 1, due_date: today() },
  category: "QUARANTINE",
  purchase_batch_id: 12,
});

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.sessionStorage.clear();
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    permissionsHandler(["tasks.view", "tasks.complete", "health.manage"]),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: [RECHECK, CHECK, RETREAT],
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        today_total: 3,
        today_offset: 0,
        overdue_total: 0,
        overdue_offset: 0,
      }),
    ),
  );
});

function renderBoard(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

describe("the tick duties on the tablet (medicine-fu-01, F09)", () => {
  it("offers the recheck only its page, and the check and re-treat duty the ticks hint", async () => {
    renderBoard("en");
    const recheck = await screen.findByTestId("worker-duty-51");
    const open = within(recheck).getByTestId("open-form-51");
    expect(open).toHaveTextContent(translate("en", "worker.recordTickCount"));
    expect(open).toHaveAttribute("href", "/health/tick-checks/4?returnTo=%2Fworker");
    expect(within(recheck).queryByTestId("complete-51")).not.toBeInTheDocument();
    expect(within(recheck).queryByTestId("skip-51")).not.toBeInTheDocument();
    expect(within(recheck).queryByTestId("treat-51")).not.toBeInTheDocument();
    for (const id of [52, 53]) {
      const card = await screen.findByTestId(`worker-duty-${id}`);
      expect(within(card).getByTestId(`complete-${id}`)).toBeInTheDocument();
      expect(within(card).getByTestId(`treat-${id}`)).toBeInTheDocument();
      expect(within(card).getByTestId(`treat-hint-${id}`)).toHaveTextContent(
        translate("en", "tasks.recordTreatmentHintTicks"),
      );
    }
  });

  it("reads in Telugu", async () => {
    renderBoard("te");
    const recheck = await screen.findByTestId("worker-duty-51");
    expect(within(recheck).getByTestId("open-form-51")).toHaveTextContent(translate("te", "worker.recordTickCount"));
    const check = await screen.findByTestId("worker-duty-52");
    expect(within(check).getByTestId("treat-hint-52")).toHaveTextContent(
      translate("te", "tasks.recordTreatmentHintTicks"),
    );
  });
});

describe("a quarantine batch's tick duties on the tablet are not its protocol duties (medicine-fu-01 repair, F2)", () => {
  beforeEach(() => {
    server.use(
      permissionsHandler(["tasks.view", "tasks.complete", "health.manage", "purchases.view"]),
      http.get("/api/tasks", () =>
        HttpResponse.json({
          today: [BATCH_RECHECK, BATCH_RETREAT, PROTOCOL],
          overdue: [],
          upcoming: [],
          awaiting: [],
          completed: [],
          today_total: 3,
          today_offset: 0,
          overdue_total: 0,
          overdue_offset: 0,
        }),
      ),
    );
  });

  it("offers Done and Skip on the batch re-treat, neither on the recheck, and no Skip on the protocol duty", async () => {
    renderBoard("en");
    const retreat = await screen.findByTestId("worker-duty-62");
    expect(within(retreat).getByTestId("complete-62")).toBeInTheDocument();
    expect(within(retreat).getByTestId("skip-62")).toBeInTheDocument();
    const recheck = await screen.findByTestId("worker-duty-61");
    expect(within(recheck).queryByTestId("complete-61")).not.toBeInTheDocument();
    expect(within(recheck).queryByTestId("skip-61")).not.toBeInTheDocument();
    const protocol = await screen.findByTestId("worker-duty-63");
    expect(within(protocol).getByTestId("complete-63")).toBeInTheDocument();
    expect(within(protocol).queryByTestId("skip-63")).not.toBeInTheDocument();
  });
});
