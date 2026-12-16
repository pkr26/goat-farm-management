/**
 * duties-07 (UI-053, product-ux-gaps-3): a duty the verifier sent back
 * ('Trough still dirty – scrub and refill') comes back to the tablet looking
 * like a fresh duty, so the cleaner taps Done again without fixing anything.
 * The card must show the verifier's note in a callout and a 'Sent back'
 * badge, and the board's offline snapshot must keep the note for the offline
 * page.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { readOfflineShift } from "@/lib/worker-offline-shift";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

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
    user: { id: 7, email: "cleaner@farm.in", name: "Lakshmi", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

const NOTE = "Trough still dirty – scrub and refill";

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id,
    title: `Duty ${id}`,
    title_key: null,
    title_args: {},
    due_date: today(),
    status: "PENDING",
    category: "CLEANING",
    auto_generated: false,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 4,
    assigned_user_id: 7,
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

/** The cleaning job the Cleaner Manager sent back, as the worker view sends
 * it: PENDING again, with the reason the verifier typed. completed_by/at
 * stay as the record of the rejected attempt (reject_task). */
const SENT_BACK = duty(51, {
  title: "Clean water troughs in BREEDING pen",
  verification_note: NOTE,
  rejected_by_id: 2,
  rejected_at: "2026-12-16T04:10:00Z",
  completed_by_id: 7,
  completed_at: "2026-12-16T03:40:00Z",
});
const FRESH = duty(52, { title: "Sweep the kidding pen" });

let board: TaskOut[] = [];

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.sessionStorage.clear();
  board = [SENT_BACK, FRESH];
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "cleaner@farm.in", name: "Lakshmi", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: board,
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        today_total: board.length,
        today_offset: 0,
        overdue_total: 0,
        overdue_offset: 0,
      }),
    ),
  );
});

afterEach(() => {
  setCurrentFarmId(null);
  window.localStorage.clear();
  window.sessionStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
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

describe("duties-07: a duty sent back by the verifier on the tablet", () => {
  it("shows the verifier's note in a callout and a 'Sent back' badge on the card", async () => {
    renderBoard("en");
    const card = await screen.findByTestId("worker-duty-51");

    const callout = within(card).getByTestId("sent-back-51");
    expect(callout).toHaveTextContent(`Sent back: ${NOTE}`);
    expect(within(card).getByTestId("sent-back-badge-51")).toHaveTextContent("Sent back");
    expect(card).toHaveAttribute("data-sent-back", "true");
    // The worker can still redo it: the duty is PENDING again.
    expect(within(card).getByTestId("complete-51")).toBeEnabled();
  });

  it("leaves a fresh duty without a callout or a badge", async () => {
    renderBoard("en");
    const card = await screen.findByTestId("worker-duty-52");

    expect(within(card).queryByTestId("sent-back-52")).toBeNull();
    expect(within(card).queryByTestId("sent-back-badge-52")).toBeNull();
    expect(card).not.toHaveAttribute("data-sent-back");
    expect(card).not.toHaveTextContent("Sent back");
  });

  it("shows the note and the badge in Telugu on the Telugu tablet, the note in the verifier's own words", async () => {
    renderBoard("te");
    const card = await screen.findByTestId("worker-duty-51");

    expect(within(card).getByTestId("sent-back-51")).toHaveTextContent(`తిరిగి పంపారు: ${NOTE}`);
    expect(within(card).getByTestId("sent-back-badge-51")).toHaveTextContent("తిరిగి పంపారు");
  });

  it("never shows a note left on a duty that is no longer pending", async () => {
    // The database clears the note when a duty leaves the rejected state
    // (ck_tasks_rejection_current_state); a stale payload must still not
    // dress a finished duty up as sent back.
    board = [duty(53, { title: "Old trough job", status: "DONE", verification_note: NOTE })];
    renderBoard("en");
    const card = await screen.findByTestId("worker-duty-53");

    expect(within(card).queryByTestId("sent-back-53")).toBeNull();
    expect(within(card).queryByTestId("sent-back-badge-53")).toBeNull();
  });

  it("keeps the note in the offline snapshot, and none for a fresh duty", async () => {
    renderBoard("en");
    await screen.findByTestId("worker-duty-51");

    await waitFor(async () => {
      const shift = await readOfflineShift();
      expect(shift?.tasks).toHaveLength(2);
    });
    const shift = await readOfflineShift();
    expect(shift?.tasks.find((task) => task.id === 51)).toMatchObject({
      title: "Clean water troughs in BREEDING pen",
      sentBackNote: NOTE,
      canComplete: true,
    });
    expect(shift?.tasks.find((task) => task.id === 52)?.sentBackNote).toBeUndefined();
  });
});
