/**
 * frontend-04 (fe-i18n-telugu-1): two purchase batches share the quarantine
 * ward, and on 29 Nov the tablet carries batch #12's day-10 PPR vaccine and
 * batch #13's day-4 deworming. The cards show only the title and the due
 * date, so each card's title must name its batch or the worker cannot tell
 * which group gets which dose.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";

import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";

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
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

// Fixed far-future dates: the assertions never depend on today.
const DUE = "2030-11-29";

/** A quarantine duty exactly as services/purchases.py writes it. */
function batchDuty(id: number, batchId: number, key: string, day: number, english: string, category: string) {
  return {
    id,
    title: `[Batch #${batchId}] ${english}`,
    due_date: DUE,
    category,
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
    created_at: "2030-11-20T00:30:00Z",
    updated_at: "2030-11-20T00:30:00Z",
    title_key: key,
    title_args: { batch_id: batchId, day, due_date: DUE },
  };
}

// quarantine-v2 re-baseline: the protocol v2's backend titles. The drench card
// shows the catalog's whole instruction, which the backend's column shortens.
const PPR =
  "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises";
const DEWORM =
  "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel";
const DEWORM_SHOWN = `${DEWORM} (leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling)`;
const REST =
  "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows";

const BOARD = {
  today: [
    batchDuty(51, 12, "quarantine_ppr_vaccine", 11, PPR, "VACCINE"),
    batchDuty(52, 13, "quarantine_deworm", 4, DEWORM, "DEWORMING"),
    // Same protocol line, two batches that arrived the same day.
    batchDuty(53, 14, "quarantine_rest", 1, REST, "QUARANTINE"),
    batchDuty(54, 15, "quarantine_rest", 1, REST, "QUARANTINE"),
  ],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 4, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

function renderBoard() {
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function cardTitle(id: number): Promise<string> {
  const card = await screen.findByTestId(`worker-duty-${id}`);
  // The title is the card's first paragraph.
  return within(card).getAllByText((_, element) => element?.tagName === "P")[0].textContent ?? "";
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
        user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.get("/api/tasks", () => HttpResponse.json(BOARD)),
  );
});

describe("worker board quarantine duties for two batches (frontend-04)", () => {
  it("names each card's batch in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderBoard();

    const ppr = await cardTitle(51);
    const deworm = await cardTitle(52);
    expect(ppr).toMatch(/^\[బ్యాచ్ #12\] రోజు 11: PPR టీకా/);
    expect(deworm).toMatch(/^\[బ్యాచ్ #13\] రోజు 4: /);

    const rest14 = await cardTitle(53);
    const rest15 = await cardTitle(54);
    expect(rest14).toMatch(/^\[బ్యాచ్ #14\] రోజులు 1–3: /);
    expect(rest15).toMatch(/^\[బ్యాచ్ #15\] రోజులు 1–3: /);
    expect(rest14).not.toBe(rest15);
    // Telugu cards stay Telugu: none falls back to the English title.
    for (const title of [ppr, deworm, rest14, rest15]) expect(title).not.toMatch(/Batch|Day|vaccinate/);
  });

  it("names each card's batch in English, matching the backend title", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderBoard();

    expect(await cardTitle(51)).toBe(`[Batch #12] ${PPR}`);
    expect(await cardTitle(52)).toBe(`[Batch #13] ${DEWORM_SHOWN}`);
    expect(await cardTitle(53)).toBe(`[Batch #14] ${REST}`);
    expect(await cardTitle(54)).toBe(`[Batch #15] ${REST}`);
  });
});
