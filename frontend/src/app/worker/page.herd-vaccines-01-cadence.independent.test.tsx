/**
 * herd-vaccines-01-cadence, independent verification (round 1), HV-F07: the
 * worker tablet's cards for the new vaccine rounds.
 *
 * Telugu-speaking workers read the farm's first PPR and goat pox rounds, the
 * 15 December rounds and the 1 May ET round on the tablet. Each card renders
 * its keyed title in the worker's language (the session date and the month
 * localized, never the ISO date, never raw braces), a row from before the
 * month joined the PPR title renders its own English title instead of a
 * `{month}` placeholder, and every one of these rounds closes only through
 * the health form: a Record link back to the board, no Done and no Skip.
 */

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { IDBFactory } from "fake-indexeddb";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { formatDate } from "@/lib/format";
import { installLanguageCatalog, LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerBoardPage from "./page";

installLanguageCatalog("te", te);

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

function today() {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, overrides: Record<string, unknown>) {
  return {
    id,
    title: "fallback",
    due_date: today(),
    category: "VACCINE",
    status: "PENDING",
    priority: null,
    notes: null,
    animal_id: null,
    animal_tag: null,
    assigned_role_id: null,
    assigned_user_id: 7,
    assigned_role_name: null,
    breeding_record_id: null,
    purchase_batch_id: null,
    recurring_series_id: null,
    recur_days: null,
    auto_generated: true,
    action_url: `/health/new?task_id=${id}`,
    requires_form: true,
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
    created_at: "2027-03-15T00:30:00Z",
    updated_at: "2027-03-15T00:30:00Z",
    title_key: null,
    title_args: {},
    ...overrides,
  };
}

const LISTED = "— listed animals only (young kids get it in the kids' rounds)";
// The backend's English titles (services/cadence _FIRST_ROUND_TITLES and
// _SERIES_ROUND_TITLES), as the payload carries them.
const PPR_FIRST_EN = `First PPR round (2027-03-15) ${LISTED}; next: 15 December`;
const POX_FIRST_EN = `First Goat Pox round (2027-03-15) ${LISTED}; next: 15 December`;
const PPR_DECEMBER_EN = `PPR round (December 2027) ${LISTED}`;
const POX_DECEMBER_EN = `Goat Pox round (December 2027) ${LISTED}`;
const MAY_EN = `ET pre-monsoon round (2027) ${LISTED}; finish by 31 May`;
// A ppr_vaccination_round row from before the month joined its title.
const LEGACY_PPR_EN = `PPR annual vaccination round (2025) ${LISTED}`;

const DUTIES = [
  duty(61, {
    title: PPR_FIRST_EN,
    title_key: "ppr_first_round",
    title_args: { session: "2027-03-15", due_date: "2027-03-15", components: ["PPR"] },
  }),
  duty(62, {
    title: POX_FIRST_EN,
    title_key: "goat_pox_first_round",
    title_args: { session: "2027-03-15", due_date: "2027-03-15", components: ["Goat Pox"] },
  }),
  duty(63, {
    title: PPR_DECEMBER_EN,
    title_key: "ppr_vaccination_round",
    title_args: { month: "December", year: 2027, due_date: "2027-12-15", components: ["PPR"] },
  }),
  duty(64, {
    title: POX_DECEMBER_EN,
    title_key: "goat_pox_round",
    title_args: {
      month: "December",
      year: 2027,
      due_date: "2027-12-15",
      components: ["Goat Pox"],
    },
  }),
  duty(65, {
    title: MAY_EN,
    title_key: "et_hs_premonsoon_round",
    title_args: {
      month: "May",
      year: 2027,
      due_date: "2027-05-01",
      components: ["Enterotoxaemia (ET)"],
    },
  }),
  duty(66, {
    title: LEGACY_PPR_EN,
    title_key: "ppr_vaccination_round",
    title_args: { year: 2025, due_date: "2025-03-01" },
  }),
];

const BOARD = {
  today: DUTIES,
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: DUTIES.length, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

function renderBoard() {
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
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
    permissionsHandler(["tasks.view", "tasks.complete", "health.manage"]),
    http.get("/api/tasks", () => HttpResponse.json(BOARD)),
  );
});

function expectRecordOnly(id: number) {
  expect(screen.getByTestId(`open-form-${id}`)).toHaveAttribute(
    "href",
    `/health/new?task_id=${id}&returnTo=%2Fworker`,
  );
  expect(screen.queryByTestId(`complete-${id}`)).not.toBeInTheDocument();
  expect(screen.queryByTestId(`skip-${id}`)).not.toBeInTheDocument();
}

describe("worker tablet: the herd vaccine rounds (herd-vaccines-01-cadence, independent)", () => {
  it("renders the first, December and May rounds in Telugu with a Record link only", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderBoard();

    const session = formatDate("2027-03-15", "te");
    const december = translate("te", "taskGen.month.12");
    const expected: Record<number, string> = {
      61: translate("te", "taskGen.ppr_first_round", { session }),
      62: translate("te", "taskGen.goat_pox_first_round", { session }),
      63: translate("te", "taskGen.ppr_vaccination_round", { month: december, year: 2027 }),
      64: translate("te", "taskGen.goat_pox_round", { month: december, year: 2027 }),
      65: translate("te", "taskGen.et_hs_premonsoon_round", { year: 2027 }),
    };
    expect(await screen.findByText(expected[61]!)).toBeInTheDocument();
    for (const [id, title] of Object.entries(expected)) {
      const card = screen.getByTestId(`worker-duty-${id}`);
      expect(card).toHaveTextContent(title);
      expect(card.textContent ?? "").not.toMatch(/\{\w+\}/);
      expect(card.textContent ?? "").not.toContain("2027-03-15");
      expect(card.textContent ?? "").not.toContain("listed animals only");
      expectRecordOnly(Number(id));
    }
    expect(expected[61]).toContain("మొదటి PPR");
    expect(expected[62]).toContain("మొదటి మేకల మశూచి");
    expect(expected[63]).toContain(december);
    expect(expected[65]).toContain("చిటుకు రోగం (ET)");
    expect(expected[65]).not.toContain("HS");
    // The legacy row: its own English title, never raw braces.
    const legacy = screen.getByTestId("worker-duty-66");
    expect(legacy).toHaveTextContent(LEGACY_PPR_EN);
    expect(legacy.textContent ?? "").not.toMatch(/\{\w+\}/);
    expectRecordOnly(66);
  });

  it("renders the backend's English titles, with the session date formatted, in English", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderBoard();

    expect(await screen.findByText(PPR_DECEMBER_EN)).toBeInTheDocument();
    expect(screen.getByText(POX_DECEMBER_EN)).toBeInTheDocument();
    expect(screen.getByText(MAY_EN)).toBeInTheDocument();
    const session = formatDate("2027-03-15", "en");
    expect(screen.getByTestId("worker-duty-61")).toHaveTextContent(
      `First PPR round (${session}) ${LISTED}; next: 15 December`,
    );
    expect(screen.getByTestId("worker-duty-62")).toHaveTextContent(
      `First Goat Pox round (${session}) ${LISTED}; next: 15 December`,
    );
    expect(screen.getByTestId("worker-duty-66")).toHaveTextContent(LEGACY_PPR_EN);
    for (const id of [61, 62, 63, 64, 65, 66]) expectRecordOnly(id);
  });
});
