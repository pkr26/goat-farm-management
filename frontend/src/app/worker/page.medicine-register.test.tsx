/**
 * medicine-register on the tablet: a FAMACHA, external-parasite, litter-check
 * or liver-tonic duty treats goats with no record form of its own, so its
 * card keeps Done (the duty still closes on its own) and adds a large
 * 'Record a treatment' link to the health record with its type preset, for
 * a holder of health.manage only, with the hint saying the duty is still
 * done on its own.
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

const SPRAYING = duty(41, {
  title: "External parasites: look over every goat",
  category: "SPRAYING",
  treatment_record_url: "/health/new?create=1&type=TREATMENT",
});
const PLAIN = duty(42, { title: "Scrub the kidding pen", category: "CLEANING", auto_generated: false });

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
        today: [SPRAYING, PLAIN],
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        today_total: 2,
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

describe("'Record a treatment' on the tablet (medicine-register)", () => {
  it("keeps Done and adds a large link to the health record with the type preset", async () => {
    renderBoard("en");
    const card = await screen.findByTestId("worker-duty-41");
    expect(within(card).getByTestId("complete-41")).toBeInTheDocument();
    const link = within(card).getByTestId("treat-41");
    expect(link).toHaveTextContent(translate("en", "worker.recordTreatment"));
    expect(link).toHaveAttribute("href", "/health/new?create=1&type=TREATMENT&returnTo=%2Fworker");
    expect(link.className).toMatch(/(^|\s)min-h-11(\s|$)/);
    expect(within(card).getByTestId("treat-hint-41")).toHaveTextContent(
      translate("en", "tasks.recordTreatmentHint"),
    );
    const plain = await screen.findByTestId("worker-duty-42");
    expect(within(plain).queryByTestId("treat-42")).not.toBeInTheDocument();
  });

  it("reads in Telugu, the tablet's default", async () => {
    renderBoard("te");
    const card = await screen.findByTestId("worker-duty-41");
    expect(within(card).getByTestId("treat-41")).toHaveTextContent(translate("te", "worker.recordTreatment"));
    expect(within(card).getByTestId("treat-hint-41")).toHaveTextContent(
      translate("te", "tasks.recordTreatmentHint"),
    );
  });

  it("offers no link without health.manage", async () => {
    server.use(permissionsHandler(["tasks.view", "tasks.complete"]));
    renderBoard("en");
    const card = await screen.findByTestId("worker-duty-41");
    expect(within(card).getByTestId("complete-41")).toBeInTheDocument();
    expect(within(card).queryByTestId("treat-41")).not.toBeInTheDocument();
  });
});
