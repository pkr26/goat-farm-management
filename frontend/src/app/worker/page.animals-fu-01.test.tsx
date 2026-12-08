/**
 * animals-fu-01: the tablet's day-45 release card names each goat the
 * release places outside its pens.
 *
 * Batch #12 is four bought does; B12-02 was recorded pregnant on arrival
 * and is at gestation day 138 on the release date. The release puts her in
 * Delivery. The card read 'release to Foundation', the crew penned all four
 * there, and she kidded among the doelings with her feed line in an empty
 * Delivery pen. The card must now name her and her pen after the pens, in
 * Telugu with the pen's Telugu label and in English without wire codes,
 * from the board payload the backend sends (title_args.exceptions).
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";

import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { TE_PEN } from "@/lib/i18n/te-glossary";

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
    user: { id: 7, email: "mover@farm.in", name: "Animal Mover", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

// Fixed, far-future dates: the assertions never depend on today.
const DUE = "2030-02-03";
const STEP = "Day 45: 10% zinc sulfate footbath → ";

function release(
  id: number,
  batchId: number,
  titleKey: string,
  destinations: string[],
  phrase: string,
  extra: Record<string, unknown> = {},
) {
  return {
    id,
    title: `[Batch #${batchId}] ${STEP}${phrase}`,
    due_date: DUE,
    category: "BUCKET_MOVE",
    status: "PENDING",
    priority: null,
    notes: null,
    animal_id: null,
    animal_tag: null,
    assigned_role_id: null,
    assigned_user_id: 7,
    assigned_role_name: null,
    breeding_record_id: null,
    purchase_batch_id: batchId,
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
    created_at: "2030-01-01T00:30:00Z",
    updated_at: "2030-01-01T00:30:00Z",
    title_key: titleKey,
    title_args: { batch_id: batchId, day: 45, due_date: DUE, destinations, ...extra },
  };
}

// As GET /api/tasks returns it (backend services/tasks.release_duty_display).
const DUE_DOE = release(
  61,
  12,
  "quarantine_release",
  ["FOUNDATION"],
  "release to FOUNDATION; except: B12-02 -> DELIVERY",
  { exceptions: [{ tag: "B12-02", bucket: "DELIVERY" }] },
);

const BOARD = {
  today: [DUE_DOE],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 1, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

function renderBoard() {
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function cardText(id: number): Promise<string> {
  const card = await screen.findByTestId(`worker-duty-${id}`);
  // The title is the card's first paragraph.
  const title = within(card).getAllByText((_, element) => element?.tagName === "P")[0];
  return title.textContent ?? "";
}

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "mover@farm.in", name: "Animal Mover", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    permissionsHandler(["tasks.view", "tasks.complete", "animals.move"]),
    http.get("/api/tasks", () => HttpResponse.json(BOARD)),
  );
});

describe("the tablet's release card names the doe due to kid (animals-fu-01)", () => {
  it("tells the Telugu crew she goes to the kidding pen", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderBoard();
    const text = await cardText(61);
    expect(text).toBe(
      `[బ్యాచ్ #12] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ ${TE_PEN.to} విడుదల; ` +
        "ఇవి తప్ప: B12-02 → ప్రసూతి",
    );
    expect(text).not.toMatch(/\b(FOUNDATION|DELIVERY)\b/);
  });

  it("says the same in English, by the pens' labels", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderBoard();
    expect(await cardText(61)).toBe(
      "[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Foundation pen; " +
        "except: B12-02 → Delivery",
    );
  });
});
