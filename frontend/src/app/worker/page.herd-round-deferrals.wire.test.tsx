/**
 * herd-round-deferrals-and-spacing, verification round 5 (convergence), on
 * the shed tablet: the duties this cluster adds reach the server through the
 * tablet's offline outbox (saved before the first request, one
 * Idempotency-Key per action and all its retries) exactly as the server
 * publishes the routes they call (src/test/openapi-wire.ts).
 *
 * - The vet's fitness review (vaccine_fitness_vet_review, a health check) is
 *   closed with Done or Skip from the card: POST /api/tasks/{id}/complete or
 *   /skip with the action's key and its saved body (performed_at; a skip's
 *   reason), and the 'Record a treatment' link opens her record.
 * - An owed-doses list is recorded only through its form: the card offers
 *   the Record link and no Done or Skip, so the outbox never sends a bare
 *   completion the server refuses.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { clearWorkerOutboxBackoff, readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { watchWire, type WireWatch } from "@/test/openapi-wire";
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

const SCOPES = { actorScope: "7", farmScope: "3" };
/** 10:00 in Nizamabad on 15 Dec 2026, a session day. */
const MORNING = new Date("2026-12-15T04:30:00.000Z");
const TODAY = "2026-12-15";

function duty(id: number, overrides: Partial<TaskOut>): TaskOut {
  return {
    id, title: `Duty ${id}`, title_key: null, title_args: {}, due_date: TODAY, status: "PENDING",
    category: "OTHER", auto_generated: true, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 5, assigned_user_id: null, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: `${TODAY}T00:30:00Z`,
    created_by_id: null, action_url: null, requires_form: false, animal_tag: null, ...overrides,
  };
}

const REVIEW = duty(72, {
  title: "Vet: examine G-7 — failed the vaccination fitness check 2 times (PPR)",
  category: "HEALTH_CHECK",
  animal_id: 7,
  animal_tag: "G-7",
  title_key: "vaccine_fitness_vet_review",
  title_args: { tag: "G-7", count: 2, programmes: ["PPR"], since: "2026-12-01", signs: ["FEVER"], due_date: TODAY },
  treatment_record_url: "/health/new?create=1&type=TREATMENT&animal_id=7",
});
const OWED = duty(71, {
  title: "Owed PPR doses (2026-12-15) — listed animals only",
  category: "VACCINE",
  title_key: "owed_vaccine_dose_session",
  title_args: { session: TODAY, components: ["PPR"], animal_ids: [4], part: 1, due_date: TODAY },
  action_url: "/health/new?task_id=71",
  requires_form: true,
});

let wire: WireWatch;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(MORNING);
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  clearWorkerOutboxBackoff();
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  wire = watchWire();
  server.use(
    permissionsHandler(["tasks.view", "tasks.complete", "health.view", "health.manage"]),
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [OWED, REVIEW], overdue: [], upcoming: [], awaiting: [], completed: [],
      today_total: 2, today_offset: 0, overdue_total: 0, overdue_offset: 0,
    })),
    http.post("/api/tasks/72/complete", () => HttpResponse.json({ ...REVIEW, status: "DONE" })),
    http.post("/api/tasks/72/skip", () => HttpResponse.json({ ...REVIEW, status: "SKIPPED" })),
  );
});

afterEach(() => {
  wire.stop();
  vi.useRealTimers();
  setCurrentFarmId(null);
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
});

function renderBoard(language: "en" | "te" = "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  renderWithProviders(<LanguageProvider><WorkerBoardPage /></LanguageProvider>, createTestQueryClient());
}

async function sentOnce(route: string) {
  await waitFor(async () => expect(await wire.to(route)).toHaveLength(1));
  const [record] = await wire.to(route);
  expect(record!.problems, `${route} as the tablet sent it`).toEqual([]);
  return record!;
}

describe("the cluster's duties on the tablet (verification round 5)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-TABLET-DONE
  it("closes the vet's fitness review with Done: the saved action's key and body, as the route takes them", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard();
    const card = await screen.findByTestId("worker-duty-72");
    expect(within(card).getByTestId("treat-72")).toHaveAttribute(
      "href", expect.stringContaining("/health/new?create=1&type=TREATMENT&animal_id=7"));
    await user.click(within(card).getByTestId("complete-72"));
    const sent = await sentOnce("POST /api/tasks/{task_id}/complete");
    expect(new URL(sent.url).pathname).toBe("/api/tasks/72/complete");
    expect(sent.body).toEqual({ performed_at: MORNING.toISOString() });
    const [saved] = await readWorkerOutbox(SCOPES);
    expect(sent.idempotencyKey).toBeTruthy();
    expect(saved).toMatchObject({ idempotencyKey: sent.idempotencyKey });
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-TABLET-DONE
  it("skips the vet's fitness review with the tablet's reason, as the route takes it", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderBoard();
    await user.click(await screen.findByTestId("skip-72"));
    const sent = await sentOnce("POST /api/tasks/{task_id}/skip");
    expect(sent.body).toEqual({ reason: translate("te", "worker.skipReason"), performed_at: MORNING.toISOString() });
    expect(sent.idempotencyKey).toBeTruthy();
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-TABLET-DONE
  it("offers an owed-doses list only its Record link: no Done or Skip the server would refuse", async () => {
    renderBoard("en");
    const card = await screen.findByTestId("worker-duty-71");
    expect(within(card).getByTestId("open-form-71")).toHaveAttribute(
      "href", expect.stringContaining("/health/new?task_id=71"));
    expect(within(card).queryByTestId("complete-71")).not.toBeInTheDocument();
    expect(within(card).queryByTestId("skip-71")).not.toBeInTheDocument();
    expect(await wire.to("POST /api/tasks/{task_id}/complete")).toEqual([]);
    expect(await wire.to("POST /api/tasks/{task_id}/skip")).toEqual([]);
  });
});
