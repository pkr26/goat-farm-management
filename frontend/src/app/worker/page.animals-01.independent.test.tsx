/**
 * animals-01-fu independent verification (round 1): the tablet scenario.
 *
 * Batch #12 holds 6 males and 4 females. Before the fix the tablet read
 * '[బ్యాచ్ #12] రోజు 45: … → ఫౌండేషన్ కు విడుదల', the crew penned all 10 in
 * Foundation, and the server recorded the 6 males in Male kids: the records
 * and the pens disagreed and fertile bought males stayed with the doelings.
 * The card must now name each pen the release uses, from the board payload
 * the backend sends (title_args.destinations, read at request time), in
 * Telugu with the pen word and in English without wire codes; a male-only
 * batch never mentions Foundation and a female-only batch never Male kids.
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

function release(id: number, batchId: number, titleKey: string, destinations: string[], phrase: string) {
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
    title_args: { batch_id: batchId, day: 45, due_date: DUE, destinations },
  };
}

// As GET /api/tasks returns them (backend api/_shared release_duty_display).
const MIXED = release(
  51,
  12,
  "quarantine_release_males",
  ["FOUNDATION", "MALE_KIDS"],
  "females to FOUNDATION, males to MALE_KIDS",
);
const MALES = release(52, 13, "quarantine_release_males", ["MALE_KIDS"], "release to MALE_KIDS");
const FEMALES = release(53, 14, "quarantine_release", ["FOUNDATION"], "release to FOUNDATION");

const BOARD = {
  today: [MIXED, MALES, FEMALES],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 3, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

const RAW_CODE = /\b(FOUNDATION|MALE_KIDS)\b/;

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

describe("the tablet's day-45 release card names the pens by sex (animals-01-fu)", () => {
  it("tells the Telugu crew where the females and the males of batch #12 go", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderBoard();

    const mixed = await cardText(51);
    expect(mixed).toBe(
      `[బ్యాచ్ #12] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఆడ మేకలు ఫౌండేషన్ ${TE_PEN.to}, ` +
        `మగ మేకలు మగ పిల్లలు ${TE_PEN.to} విడుదల`,
    );

    const males = await cardText(52);
    expect(males).toBe(
      `[బ్యాచ్ #13] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → మగ పిల్లల ${TE_PEN.to} విడుదల`,
    );
    expect(males).not.toContain("ఫౌండేషన్");

    const females = await cardText(53);
    expect(females).toBe(
      `[బ్యాచ్ #14] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ ${TE_PEN.to} విడుదల`,
    );
    expect(females).not.toContain("మగ");

    for (const text of [mixed, males, females]) {
      expect(text).not.toMatch(/ కు( |$)/);
      expect(text).not.toMatch(RAW_CODE);
      // Never the payload's English fallback.
      expect(text).not.toContain("zinc sulfate footbath");
    }
  });

  it("reads the same pens in English, by their labels", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderBoard();

    const mixed = await cardText(51);
    expect(mixed).toContain("[Batch #12] Day 45: 10% zinc sulfate footbath → females to");
    expect(mixed.indexOf("Foundation")).toBeGreaterThan(mixed.indexOf("females"));
    expect(mixed.indexOf("Male kids")).toBeGreaterThan(mixed.indexOf("males to"));

    const males = await cardText(52);
    expect(males).toMatch(/^\[Batch #13\] Day 45: 10% zinc sulfate footbath → release to .*Male kids/);
    expect(males).not.toContain("Foundation");

    expect(await cardText(53)).toBe(
      // animals-fu-01 (rider 5): one English pattern for the release keys.
      "[Batch #14] Day 45: 10% zinc sulfate footbath → release to the Foundation pen",
    );
    for (const id of [51, 52, 53]) {
      expect(await cardText(id), String(id)).not.toMatch(RAW_CODE);
    }
  });
});
