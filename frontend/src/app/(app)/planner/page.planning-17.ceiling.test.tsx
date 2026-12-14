/**
 * planning-17, remediation, on the Planner: a farm whose records hold three
 * 12-month weights keyed 950 kg calibrates to a 950 kg curve with the adult
 * buck on the 1000 kg cap (950 x 1.1 = 1045 kg is over the buck's own 1000 kg
 * ceiling, so the server caps the floor there). Before the cap, the server
 * answered 500 and "Use farm records" failed (planner.toast.calibrateFailed).
 * The Planner has no client-side buck check: it takes that document, says
 * so in Telugu, keeps the plan controls open and sends it to the plan as it
 * came.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, interpolate, type MessageKey } from "@/lib/i18n";
import teCatalog from "@/lib/i18n/te";
import { farmCalibration } from "@/test/fixtures/farm-calibration";
import { server, TEST_FARMS } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import PlannerPage from "./page";

const toastMocks = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMocks }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/planner",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const FINANCE = {
  nlm_subsidy: false,
  nlm_unit_females: null,
  nlm_unit_males: null,
  nlm_eligible_capital_cost: null,
  nlm_approved_subsidy_amount: null,
  nlm_subsidy_receipts: [],
};

/** The backend's _MALE_ADULT_WEIGHT_FLOOR_METHOD (services/simulation_calibration.py). */
const FLOOR_METHOD =
  "Raised to the heaviest calibrated yearling weight plus the young-male weight premium, " +
  "so an adult male never weighs less than a young male";

const HEAVY_GROWTH = {
  birth_weight_kg: 950,
  weight_by_age_months: Array<number>(13).fill(950),
  adult_weight_doe_kg: 950,
  adult_weight_buck_kg: 1000,
  young_male_weight_premium: 0.1,
};

function defaults() {
  return {
    meta: { horizon_months: 60, start_year_month: farmToday().slice(0, 7) },
    herd: { does: 50, bucks: 2 },
    sales: { meat_price_per_kg: 370 },
    finance: FINANCE,
  };
}

const EVIDENCE_PERIOD = { period_start: "2024-12-01", period_end: "2026-12-01" };

const HEAVY_CALIBRATION = farmCalibration(
  { ...defaults(), growth: HEAVY_GROWTH },
  {
    evidence: [
      {
        path: "growth.weight_by_age_months",
        previous_value: [2.5, 5.0, 7.5, 12.1, 13.5, 15.0, 17.0, 18.5, 20.0, 22.2, 23.5, 24.6, 25.6],
        calibrated_value: HEAVY_GROWTH.weight_by_age_months,
        sample_size: 5,
        confidence: "low",
        method:
          "Median recorded weight per age-month, isotonic-fitted; unobserved ages " +
          "interpolated between fitted points and the preset shape rescaled outside them",
        source: "weight_records",
        ...EVIDENCE_PERIOD,
      },
      {
        path: "growth.adult_weight_buck_kg",
        previous_value: 35,
        calibrated_value: 1000,
        sample_size: 5,
        confidence: "low",
        method: FLOOR_METHOD,
        source: "weight_records",
        ...EVIDENCE_PERIOD,
      },
    ],
  },
);

function report(start: string) {
  const evaluation = {
    targets: [],
    npv: 0,
    minimum_cash_balance: 0,
    minimum_cash_month: 1,
    additional_working_capital_required: 0,
    total_shortfall: 0,
    all_met: true,
  };
  return {
    start_year_month: start,
    horizon_months: 60,
    targets_echo: [],
    plan: {
      before: evaluation,
      after: null,
      recommended_purchases: [],
      gaps_closed: true,
      probabilities: null,
      notes: [],
    },
    stage_plan: [],
    actions: [],
    chains: [],
    notes: [],
  };
}

type PlanBody = {
  assumptions: { meta: { start_year_month: string }; growth?: Record<string, unknown> };
};

async function renderPlanner() {
  const state = { defaultsCalls: 0, planBodies: [] as PlanBody[] };
  server.use(
    http.get("/api/auth/farms", () => HttpResponse.json(TEST_FARMS)),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
    ),
    http.get("/api/simulation/defaults", () => {
      state.defaultsCalls += 1;
      return HttpResponse.json(defaults());
    }),
    http.get("/api/simulation/calibration", () => HttpResponse.json(HEAVY_CALIBRATION)),
    http.get("/api/planner/plans", () =>
      HttpResponse.json({ items: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/planner/plan", async ({ request }) => {
      const body = (await request.json()) as PlanBody;
      state.planBodies.push(body);
      return HttpResponse.json(report(body.assumptions.meta.start_year_month));
    }),
  );
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <PlannerPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await waitFor(() => expect(state.defaultsCalls).toBeGreaterThan(0));
  await waitFor(() => expect(document.getElementById("planner-start")).not.toBeNull());
  return { state, user };
}

/** The Telugu catalog value of a key (every key this file reads has one). */
function te(key: MessageKey): string {
  const value = teCatalog[key];
  expect(value, key).toBeTruthy();
  return value as string;
}

beforeEach(() => {
  toastMocks.error.mockClear();
  toastMocks.success.mockClear();
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("Planner: 'Use farm records' with the buck on the 1000 kg cap (planning-17)", () => {
  it("takes the capped calibration in Telugu and plans with it as it came", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const { state, user } = await renderPlanner();
    await user.click(
      await screen.findByRole("button", { name: te("planner.basis.useFarmRecords") }),
    );

    await waitFor(() =>
      expect(toastMocks.success).toHaveBeenCalledWith(
        interpolate(te("planner.toast.calibrated"), { count: 2 }),
      ),
    );
    expect(toastMocks.error).not.toHaveBeenCalled();
    expect(await screen.findByTestId("planner-calibration-summary")).toBeInTheDocument();

    const addTarget = screen.getByRole("button", { name: te("planner.targets.add") });
    expect(addTarget).toBeEnabled();
    await user.click(addTarget);
    const plan = screen.getByRole("button", { name: te("planner.run.button") });
    expect(plan).toBeEnabled();
    await user.click(plan);
    await waitFor(() => expect(state.planBodies).toHaveLength(1));
    expect(state.planBodies[0]!.assumptions.growth).toMatchObject(HEAVY_GROWTH);
  });
});
