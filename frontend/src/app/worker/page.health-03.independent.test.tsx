/**
 * health-03 independent verification (round 5): the worker tablet's duty
 * cards for the young-stock vaccination rounds and the litter checks.
 *
 * Telugu-speaking workers read these duties on the tablet, not on the
 * manager board. Each card must render the keyed title in the worker's
 * language, with the programme names, the month and the "listed animals
 * only" instruction localized (verification round 4 retitled the booster
 * duty so nobody doses a whole kids' pen), and never fall back to the
 * payload's English title. The vaccination rounds keep their link to the
 * health form for a worker who may record health events.
 */

// dated-repeats-and-young-stock-guards re-baseline: the booster round is the
// 'Booster and repeat round' (register KNOWN-GAP: it also lists dated repeats).

import { screen } from "@testing-library/react";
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

function today() {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, overrides: Record<string, unknown>) {
  return {
    id,
    title: "fallback",
    due_date: today(),
    category: "OTHER",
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
    created_at: "2026-03-01T00:30:00Z",
    updated_at: "2026-03-01T00:30:00Z",
    title_key: null,
    title_args: {},
    ...overrides,
  };
}

// The backend's English fallback titles (services/cadence.py, kidding.py).
const BOOSTER_EN =
  "Booster and repeat round (March 2026): Goat Pox — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)";
const FIRST_DOSE_EN =
  "Kids' first vaccinations at 3 months (March 2026): FMD, PPR, Goat Pox — listed kids only (younger kids get theirs in a later month's round)";
// kidding-litter-and-colostrum re-baseline (register LITTER-CHECKS): the
// check states the decided rules.
const COCCIDIOSIS_EN =
  "Kid coccidiosis check: NZB-014's litter at 4 weeks — pooled kid dung for oocysts; watery/bloody scours: coccidiosis drug + fluids today; 5,000+/g, no scours: new bedding, recount in 7 days";

const BOARD = {
  today: [
    duty(21, {
      title: BOOSTER_EN,
      category: "VACCINE",
      action_url: "/health/new?task_id=21",
      title_key: "young_stock_booster_round",
      title_args: { components: ["Goat Pox"], month: "March", year: 2026, due_date: "2026-03-01" },
    }),
    duty(22, {
      title: FIRST_DOSE_EN,
      category: "VACCINE",
      action_url: "/health/new?task_id=22",
      title_key: "young_stock_first_dose_round",
      title_args: {
        components: ["FMD", "PPR", "Goat Pox"],
        age_months: 3,
        month: "March",
        year: 2026,
        due_date: "2026-03-01",
      },
    }),
    duty(23, {
      title: COCCIDIOSIS_EN,
      category: "HEALTH_CHECK",
      breeding_record_id: 9,
      title_key: "kid_coccidiosis_check",
      title_args: { tag: "NZB-014", due_date: "2026-03-01" },
    }),
  ],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 3, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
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

describe("worker tablet: young-stock duties (independent, round 5)", () => {
  it("renders the kids' rounds and the litter check fully in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderBoard();

    const booster = await screen.findByText(
      "బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్ (మార్చి 2026): మేకల మశూచి (గోట్ పాక్స్) — లిస్టులో ఉన్న మేకలకు మాత్రమే (వాటికి రెండో డోసు లేదా తేదీ ప్రకారం మళ్లీ వేసే డోసు సమయం వచ్చింది; ఈ మధ్యే మొదటి డోసు పడిన మేకలకు ఇంకా సమయం రాలేదు)",
    );
    expect(booster).toBeInTheDocument();
    expect(
      screen.getByText(
        "మేక పిల్లలకు 3 నెలల మొదటి టీకాలు (మార్చి 2026): గాలికుంటు (FMD), PPR, మేకల మశూచి (గోట్ పాక్స్) — లిస్టులో ఉన్న పిల్లలకు మాత్రమే (ఇంకా వయసు రాని పిల్లలకు తర్వాతి నెలల రౌండ్లలో వేస్తారు)",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/NZB-014 పిల్లలకు 4 వారాలు/)).toBeInTheDocument();
    for (const english of [BOOSTER_EN, FIRST_DOSE_EN, COCCIDIOSIS_EN]) {
      expect(screen.queryByText(english)).not.toBeInTheDocument();
    }
    expect(screen.queryByText(/listed animals only|second dose|Booster round/)).not.toBeInTheDocument();
    // The vaccination rounds still open the health form from the tablet.
    expect(screen.getByTestId("open-form-21")).toHaveAttribute(
      "href",
      "/health/new?task_id=21&returnTo=%2Fworker",
    );
    expect(screen.getByTestId("open-form-22")).toHaveAttribute(
      "href",
      "/health/new?task_id=22&returnTo=%2Fworker",
    );
  });

  it("renders the backend's English titles through the English catalog", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderBoard();

    expect(await screen.findByText(BOOSTER_EN)).toBeInTheDocument();
    expect(screen.getByText(FIRST_DOSE_EN)).toBeInTheDocument();
    expect(screen.getByText(COCCIDIOSIS_EN)).toBeInTheDocument();
  });
});
