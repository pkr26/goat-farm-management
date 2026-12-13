/**
 * Simulation page: result and editor behaviours the other suites leave open —
 * the sensitivity ranking measured on the widest swing, the truncated
 * assumptions fingerprint, a verdict section that carries no figures, the
 * save dialog's dismissal and blank-name gate, the uncertainty
 * checkpoints across mismatched percentile bands, a repeated
 * optimizer alternative, a comparison payload with unnamed columns, the
 * ordering guard that decides whether a late herd snapshot may still land in
 * the editor, and a fresh result that stays fresh when the server tidies the
 * inputs it ran (planning-15).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { SimulationAssumptions } from "@/api/generated/models";
import { LanguageProvider, useLanguage } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import SimulationPage from "./page";

const toastMocks = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMocks }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/simulation",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const MANAGE_PERMS = ["simulation.view", "simulation.manage"];

/** Sparse but valid full assumptions object (only present keys render). */
const DEFAULTS = {
  meta: { horizon_months: 60, start_year_month: "2026-01" },
  herd: { does: 50, bucks: 2, foundation_flock_state: "open" },
  finance: { interest_rate_annual: 0.12 },
};

function monthRow(overrides: Record<string, unknown> = {}) {
  return {
    month: 1,
    calendar_month: 1,
    f_kids: 0,
    f_weaners: 0,
    f_growers: 0,
    open_does: 50,
    pregnant_does: 0,
    lactating_does: 0,
    m_kids: 0,
    m_weaners: 0,
    m_growers: 0,
    bucks: 2,
    total_herd: 52,
    births: 0,
    deaths: 0,
    sales_head: 0,
    sales_revenue: 0,
    meat_price_per_kg: 350,
    culls_head: 0,
    cull_revenue: 0,
    milk_revenue: 0,
    manure_revenue: 0,
    purchases_head: 0,
    purchase_cost: 0,
    feed_green_kg: 0,
    feed_homegrown_green_kg: 0,
    feed_purchased_green_kg: 0,
    feed_dry_kg: 0,
    feed_concentrate_kg: 0,
    feed_cost: 4000,
    vet_cost: 500,
    labour_cost: 2000,
    insurance_cost: 100,
    misc_cost: 400,
    selling_cost: 0,
    depreciation: 0,
    tax: 0,
    terminal_value: 0,
    debt_service: 0,
    net_cash_flow: -7000,
    cumulative_cash_flow: -7000,
    cash_balance: 43000,
    fodder_surplus_kg: 0,
    fodder_stock_kg_dm: 0,
    fodder_waste_kg_dm: 0,
    ...overrides,
  };
}

const RESULT = {
  months: [monthRow(), monthRow({ month: 2, calendar_month: 2, births: 4 })],
  annual_pl: [
    {
      year: 1,
      meat_revenue: 100000,
      cull_revenue: 5000,
      milk_revenue: 10000,
      manure_revenue: 5000,
      total_revenue: 120000,
      feed_cost: 48000,
      vet_cost: 6000,
      labour_cost: 24000,
      insurance_cost: 2000,
      misc_cost: 10000,
      selling_cost: 0,
      stock_purchases: 0,
      total_opex: 90000,
      ebitda: 30000,
      depreciation: 5000,
      ebit: 25000,
      interest: 0,
      profit_before_tax: 25000,
      tax: 0,
      profit_after_tax: 25000,
      principal: 0,
      debt_service: 0,
      terminal_value: 0,
      net_cash_flow: 30000,
    },
  ],
  metrics: {
    project_cost: 500000,
    loan_amount: 250000,
    subsidy_amount: 100000,
    equity: 150000,
    npv: 234567,
    irr: 0.18,
    mirr: 0.16,
    bcr: 1.42,
    dscr_per_year: [1.8],
    avg_dscr: 1.8,
    min_dscr: 1.8,
    payback_month: 30,
    break_even_meat_price_per_kg: 320,
    peak_capacity_head: 58,
    terminal_value: 150000,
    tax_total: 0,
    accounting_profit_total: 25000,
    minimum_cash_balance: 43000,
    minimum_cash_month: 1,
    additional_working_capital_required: 0,
    operating_margin: 0.25,
  },
  amortization: [],
  feed_summary: {
    annual_green_kg: [],
    annual_homegrown_green_kg: [],
    annual_purchased_green_kg: [],
    annual_dry_kg: [],
    annual_concentrate_kg: [],
    annual_feed_cost: [],
    annual_fodder_waste_kg_dm: [],
    land_requirement_acres: 0,
    fodder_deficit_months: 0,
    peak_fodder_stock_kg_dm: 0,
  },
  project_cost_breakdown: {
    shed_cost: 200000,
    equipment_cost: 50000,
    stock_cost: 200000,
    working_capital: 50000,
    capacity_places: 58,
    capacity_basis: "projected_peak",
    projected_peak_head: 52.4,
  },
  terminal_value_breakdown: {
    livestock: 100000,
    shed: 30000,
    equipment: 5000,
    working_capital: 15000,
    total: 150000,
  },
  model_version: "3.0.0",
  assumptions_fingerprint: "0123456789abcdef0123456789abcdef",
  metric_explanations: [],
  narrative_report: [],
  monte_carlo: null,
  sensitivity: null,
  optimization: null,
};

/** Percentile band of `length` months; each percentile sits one step apart. */
function band(length: number, base: number, step: number) {
  const series = (offset: number) =>
    Array.from({ length }, (_, index) => base + offset * step + index * step);
  return {
    p5: series(0),
    p25: series(1),
    p50: series(2),
    p75: series(3),
    p95: series(4),
  };
}

function monteCarlo(overrides: Record<string, unknown> = {}) {
  return {
    runs: 500,
    seed: 42,
    herd_percentiles: band(24, 40, 1),
    cash_percentiles: band(24, -10000, 1000),
    liquidity_percentiles: band(24, -10000, 1000),
    npv_mean: 180000,
    npv_std: 50000,
    npv_p5: -10000,
    npv_p50: 175000,
    npv_p95: 260000,
    prob_npv_negative: 0,
    prob_liquidity_shortfall: 0,
    prob_dscr_below_one: 0,
    minimum_cash_p5: 5000,
    minimum_cash_p50: 12000,
    ending_cash_p5: 20000,
    ending_cash_p50: 90000,
    mean_disease_outbreaks: 0.4,
    mean_drought_events: 0.25,
    mean_market_crashes: 0.1,
    npv_histogram_counts: Array.from({ length: 20 }, () => 25),
    npv_histogram_edges: Array.from({ length: 21 }, (_, i) => -100000 + i * 25000),
    ...overrides,
  };
}

function candidate(overrides: Record<string, unknown> = {}) {
  return {
    rank: 0,
    starting_does: 50,
    starting_bucks: 2,
    max_breeding_does: 100,
    sale_age_months: 18,
    female_retention_fraction: 0.5,
    loan_fraction: 0.5,
    project_cost: 500000,
    capacity_places: 58,
    projected_peak_head: 70,
    npv: 234567,
    irr: 0.18,
    min_dscr: 1.8,
    minimum_cash_balance: 25000,
    funding_gap: 0,
    feasible: true,
    constraint_violations: [],
    ...overrides,
  };
}

function scenario(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    farm_id: 1,
    name: "Plan A",
    notes: "",
    assumptions: DEFAULTS,
    revision: 3,
    valid: true,
    validation_error: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
    ...overrides,
  };
}

const SNAPSHOT = {
  does: 48,
  bucks: 3,
  f_kids: 4,
  f_weaners: 5,
  f_growers: 6,
  m_kids: 3,
  m_weaners: 2,
  m_growers: 1,
  total_head: 72,
};

const STALE_SNAPSHOT =
  "The editor changed while the herd snapshot was loading. Click “Use current herd” again to replace it deliberately.";

/** Breeds + defaults + scenario list; the run POST returns `runResult`. */
function registerApiHandlers(
  options: {
    scenarios?: unknown[];
    runResult?: unknown;
    breeds?: unknown;
    permissions?: string[];
    onDefaults?: (params: URLSearchParams) => void;
    defaults?: (params: URLSearchParams) => unknown;
  } = {},
) {
  server.use(
    permissionsHandler(options.permissions ?? MANAGE_PERMS),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json(
        options.breeds ?? { breeds: ["osmanabadi"], systems: ["stall_fed"] },
      ),
    ),
    http.get("/api/simulation/defaults", ({ request }) => {
      const params = new URL(request.url).searchParams;
      options.onDefaults?.(params);
      return HttpResponse.json(options.defaults?.(params) ?? DEFAULTS);
    }),
    http.get("/api/simulation/scenarios", ({ request }) => {
      const scenarios = options.scenarios ?? [];
      const params = new URL(request.url).searchParams;
      const limit = Number(params.get("limit") ?? 20);
      const offset = Number(params.get("offset") ?? 0);
      return HttpResponse.json({
        items: scenarios.slice(offset, offset + limit),
        total: scenarios.length,
        limit,
        offset,
      });
    }),
    http.post("/api/simulation/run", () =>
      HttpResponse.json(options.runResult ?? RESULT),
    ),
  );
}

/** Render the page and wait for the auto-loaded defaults to reach the editor. */
async function renderLoaded(
  options?: Parameters<typeof registerApiHandlers>[0],
) {
  registerApiHandlers(options);
  const user = userEvent.setup();
  renderWithProviders(<SimulationPage />);
  expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
  return user;
}

/** Run the editor assumptions and wait for the results section. */
async function runAdHoc(options?: Parameters<typeof registerApiHandlers>[0]) {
  const user = await renderLoaded(options);
  await user.click(screen.getByRole("button", { name: "Run simulation" }));
  expect(
    await screen.findByText("Source: Current editor assumptions"),
  ).toBeInTheDocument();
  return user;
}

function cardOf(title: string): HTMLElement {
  return screen.getByText(title).closest("[data-slot='card']") as HTMLElement;
}

function cells(row: HTMLElement): HTMLElement[] {
  return within(row).getAllByRole("cell");
}

describe("executed decision evidence", () => {
  it("binds a stored run to its executed revision even when the cached list is older", async () => {
    const user = await renderLoaded({ scenarios: [scenario()] });
    server.use(http.post("/api/simulation/scenarios/1/run", () => HttpResponse.json({
      ...RESULT, executed_scenario_revision: 4,
      executed_assumptions: { ...DEFAULTS, herd: { ...DEFAULTS.herd, does: 75 } },
      assumptions_fingerprint: "actual-current-revision-sha256",
    })));
    const row = (await screen.findByText("Plan A")).closest("tr")!;
    await user.click(within(row).getByRole("button", { name: "Run" }));
    expect(await screen.findByText("Executed saved revision: 4")).toBeInTheDocument();
    expect(screen.getByTitle("actual-current-revision-sha256")).toBeInTheDocument();
    expect(screen.getByText(/These results do not match the current saved scenario/i)).toBeInTheDocument();
    expect(screen.queryByText(/Execution snapshot unavailable/)).not.toBeInTheDocument();
  });

  it("withholds an arbitrary returned IRR and displays the solver status", async () => {
    await runAdHoc({ runResult: { ...RESULT,
      metrics: { ...RESULT.metrics, irr: 0.87654, irr_status: "multiple_roots" } } });
    expect(screen.getByText(/IRR assessment: Multiple roots/i)).toBeInTheDocument();
    expect(screen.queryByText("87.7%")).not.toBeInTheDocument();
    expect(screen.getByText("IRR").closest("[data-slot='card']")).toHaveTextContent("—");
  });
});

/** POST /run's executed_assumptions as the backend really sends it: the
 * validated model, serialized without exclude_none (engine.py
 * run_simulation → api/simulation.py run_adhoc). It differs from what the
 * editor sent in these ways (backend/app/simulation/assumptions.py), each
 * pinned against the real API by test_simulation_api.py::
 * test_run_echo_is_the_tidied_payload_and_runs_to_the_same_figures:
 * - HerdEventAssumptions.age_months defaults to None, so an event the editor
 *   added without the key comes back with age_months: null;
 * - festival_date_overrides are sorted and festival_sale_months is recomputed
 *   from them (_festival_months_within_horizon): with a 2026-08 start,
 *   2027-05-27 is simulation month (2027 − 2026) × 12 + 5 − 8 + 1 = 10, so
 *   [10, 22, …, 115] comes back as [10];
 * - a hand-edited seasonal curve is rescaled to mean 1.0
 *   (_user_seasonality_normalizes_to_mean_one): eleven 1.0s and a December
 *   1.3 average 12.3 / 12 = 1.025, so December comes back as 1.3 / 1.025;
 * - breed_price_premium_pct is folded into meat_price_per_kg and reset to 0
 *   (_fold_breed_price_premium): ₹370/kg at 20% comes back as ₹444/kg.
 * The tidy-up is deterministic and idempotent: echoing an echo changes
 * nothing. */
function serverEcho(sent: SimulationAssumptions): SimulationAssumptions {
  const echo = structuredClone(sent);
  echo.events = (echo.events ?? []).map((event) => ({ ...event, age_months: event.age_months ?? null }));
  const sales = echo.sales;
  if (!sales) return echo;
  if (sales.festival_date_overrides) {
    const [startYear, startMonth] = echo.meta!.start_year_month!.split("-").map(Number);
    const horizon = echo.meta!.horizon_months!;
    sales.festival_date_overrides = [...sales.festival_date_overrides].sort();
    sales.festival_sale_months = [...new Set(sales.festival_date_overrides.map((iso) => {
      const [year, month] = iso.split("-").map(Number);
      return (year - startYear) * 12 + month - startMonth + 1;
    }))].filter((month) => month >= 1 && month <= horizon).sort((a, b) => a - b);
  }
  const curve = sales.monthly_meat_price_multipliers;
  if (curve) {
    const mean = curve.reduce((sum, value) => sum + value, 0) / curve.length;
    if (Math.abs(mean - 1) > 1e-12)
      sales.monthly_meat_price_multipliers = curve.map((value) => value / mean);
  }
  if (sales.breed_price_premium_pct) {
    sales.meat_price_per_kg = sales.meat_price_per_kg! * (1 + sales.breed_price_premium_pct);
    sales.breed_price_premium_pct = 0;
  }
  return echo;
}

/** Defaults with the sales inputs the server tidies: the real 2026-08 Bakrid
 * chain for a 120-month horizon and a flat seasonal curve. */
const ECHO_DEFAULTS = {
  ...DEFAULTS,
  meta: { horizon_months: 120, start_year_month: "2026-08" },
  sales: {
    meat_price_per_kg: 370,
    breed_price_premium_pct: 0,
    monthly_meat_price_multipliers: Array(12).fill(1),
    festival_sale_months: [10, 22, 33, 45, 57, 68, 80, 91, 103, 115],
    festival_date_overrides: null,
    festival_date_source: null,
  },
} as SimulationAssumptions;

describe("SimulationPage fresh results when the server tidies the inputs (planning-15)", () => {
  const STALE_EDITOR = /These results do not match the current editor assumptions/;
  const STALE_SCENARIO = /These results do not match the current saved scenario/;

  /** Render with ECHO_DEFAULTS and a /run handler that echoes like the
   * backend. Each run gets its own fingerprint so a test can wait for it. */
  async function renderWithEcho(options: Parameters<typeof registerApiHandlers>[0] = {}) {
    const runs: SimulationAssumptions[] = [];
    const user = await renderLoaded({ defaults: () => ECHO_DEFAULTS, ...options });
    server.use(
      http.post("/api/simulation/run", async ({ request }) => {
        const body = (await request.json()) as { assumptions: SimulationAssumptions };
        runs.push(body.assumptions);
        return HttpResponse.json({
          ...RESULT,
          assumptions_fingerprint: `editor-run-${runs.length}`,
          executed_assumptions: serverEcho(body.assumptions),
        });
      }),
    );
    async function run() {
      const before = runs.length;
      await user.click(screen.getByRole("button", { name: "Run simulation" }));
      expect(await screen.findByTitle(`editor-run-${before + 1}`)).toBeInTheDocument();
    }
    return { user, runs, run };
  }

  async function openSales(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByText("Sales"));
  }

  it("keeps a run with an added herd event fresh, flags a real edit after it, and a rerun clears it", async () => {
    const { user, runs, run } = await renderWithEcho();
    await user.click(screen.getByRole("button", { name: "Add event" }));

    await run();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
    // A new event carries the server's own shape: no arrival age.
    expect(runs[0].events).toEqual([
      { month: 12, kind: "purchase", animal_class: "doe", count: 10, price_per_head: null, age_months: null },
    ]);

    const does = screen.getByLabelText("Does");
    await user.clear(does);
    await user.type(does, "51");
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();

    await run();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
  });

  it("keeps a run with repeat-plan rows fresh", async () => {
    const { user, runs, run } = await renderWithEcho();
    await user.click(screen.getByRole("button", { name: "Repeat plan" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Generate rows" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await run();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
    expect(runs[0].events).toHaveLength(6);
    for (const event of runs[0].events ?? []) expect(event).toHaveProperty("age_months", null);

    const count = screen.getAllByLabelText("Count")[5];
    await user.clear(count);
    await user.type(count, "11");
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
  });

  it("keeps a run with a confirmed festival date fresh without rewriting the editor", async () => {
    const { user, runs, run } = await renderWithEcho();
    await openSales(user);
    const dates = screen.getByLabelText("Confirmed festival dates (optional)");
    fireEvent.change(dates, { target: { value: "2027-05-27" } });

    await run();
    expect(runs[0].sales?.festival_date_overrides).toEqual(["2027-05-27"]);
    expect(serverEcho(runs[0]).sales?.festival_sale_months).toEqual([10]);
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
    // planning-01: while confirmed dates are set the server works the months
    // out from them, so the editor says so instead of offering the list.
    expect(screen.getByTestId("festival-months-dates")).toBeInTheDocument();

    fireEvent.change(dates, { target: { value: "2028-05-16" } });
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
    // The echo is not copied back: the next run still carries the list the
    // farmer had, not the echo's [10].
    await run();
    expect(runs[1].sales?.festival_sale_months).toEqual([10, 22, 33, 45, 57, 68, 80, 91, 103, 115]);
  });

  it("keeps a run with an edited seasonal curve fresh without rewriting the editor", async () => {
    const { user, runs, run } = await renderWithEcho();
    await openSales(user);
    const curve = screen.getByLabelText(/Monthly Meat Price Multipliers/);
    fireEvent.change(curve, { target: { value: "1,1,1,1,1,1,1,1,1,1,1,1.3" } });

    await run();
    expect(runs[0].sales?.monthly_meat_price_multipliers?.[11]).toBe(1.3);
    expect(serverEcho(runs[0]).sales?.monthly_meat_price_multipliers?.[11]).toBeCloseTo(1.3 / 1.025, 12);
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
    expect(curve).toHaveValue("1,1,1,1,1,1,1,1,1,1,1,1.3");

    fireEvent.change(curve, { target: { value: "1,1,1,1,1,1,1,1,1,1,1,1.4" } });
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
  });

  it("keeps a run with a breed premium fresh without rewriting the editor", async () => {
    const { user, runs, run } = await renderWithEcho();
    await openSales(user);
    const premium = screen.getByLabelText("Breed Price Premium Pct");
    fireEvent.change(premium, { target: { value: "0.2" } });

    await run();
    expect(runs[0].sales).toMatchObject({ meat_price_per_kg: 370, breed_price_premium_pct: 0.2 });
    expect(serverEcho(runs[0]).sales).toMatchObject({ meat_price_per_kg: 444, breed_price_premium_pct: 0 });
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
    expect(premium).toHaveValue(0.2);
    expect(screen.getByLabelText("Meat Price Per Kg")).toHaveValue(370);

    fireEvent.change(premium, { target: { value: "0.25" } });
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
  });

  // The pre-fix page bound an ad-hoc result to the server's echo, so loading
  // the saved, tidied copy of the same assumptions read as current. Binding
  // only to the editor payload would have turned that into a false banner.
  it("still reads as current after the tidied copy of the same assumptions is loaded", async () => {
    const tidied = serverEcho({
      ...ECHO_DEFAULTS,
      sales: { ...ECHO_DEFAULTS.sales, breed_price_premium_pct: 0.2 },
    });
    const { user, run } = await renderWithEcho({
      scenarios: [
        scenario({ id: 1, name: "Premium plan", assumptions: tidied }),
        scenario({
          id: 2,
          name: "Other plan",
          assumptions: { ...tidied, herd: { ...tidied.herd, does: 60 } },
        }),
      ],
    });
    await openSales(user);
    fireEvent.change(screen.getByLabelText("Breed Price Premium Pct"), { target: { value: "0.2" } });
    await run();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    const premiumRow = screen.getByText("Premium plan").closest("tr") as HTMLElement;
    await user.click(within(premiumRow).getByRole("button", { name: "Load" }));
    expect(screen.getByText("Editing scenario: Premium plan")).toBeInTheDocument();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    const otherRow = screen.getByText("Other plan").closest("tr") as HTMLElement;
    await user.click(within(otherRow).getByRole("button", { name: "Load" }));
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
  });

  /** One saved scenario whose PATCH stores the tidied form, as the backend
   * does (model_dump_json of the validated model), and whose saved run
   * executes whatever revision is stored. */
  async function renderSavedPlan() {
    const scenarios = [scenario({ id: 1, name: "Plan A", assumptions: ECHO_DEFAULTS, revision: 3 })];
    const savedRuns: number[] = [];
    const rendered = await renderWithEcho({ scenarios });
    server.use(
      http.patch("/api/simulation/scenarios/1", async ({ request }) => {
        const body = (await request.json()) as {
          assumptions: SimulationAssumptions;
          expected_revision: number;
        };
        scenarios[0] = scenario({
          id: 1,
          name: "Plan A",
          assumptions: serverEcho(body.assumptions),
          revision: body.expected_revision + 1,
        });
        return HttpResponse.json(scenarios[0]);
      }),
      http.post("/api/simulation/scenarios/1/run", () => {
        savedRuns.push(scenarios[0].revision);
        return HttpResponse.json({
          ...RESULT,
          assumptions_fingerprint: `saved-run-${savedRuns.length}`,
          executed_assumptions: scenarios[0].assumptions,
          executed_scenario_revision: scenarios[0].revision,
        });
      }),
    );
    async function runSaved() {
      const before = savedRuns.length;
      const row = screen.getByText("Plan A").closest("tr") as HTMLElement;
      await rendered.user.click(within(row).getByRole("button", { name: "Run" }));
      expect(await screen.findByTitle(`saved-run-${before + 1}`)).toBeInTheDocument();
    }
    return { ...rendered, scenarios, savedRuns, runSaved };
  }

  it("keeps a saved run fresh after this editor updated the scenario with inputs the server tidies", async () => {
    const { user, scenarios, savedRuns, runSaved } = await renderSavedPlan();
    await user.click(screen.getByRole("button", { name: "Load" }));
    await openSales(user);
    fireEvent.change(screen.getByLabelText("Breed Price Premium Pct"), { target: { value: "0.2" } });
    await user.click(screen.getByRole("button", { name: "Update Plan A" }));
    await waitFor(() => expect(scenarios[0].revision).toBe(4));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Update Plan A" })).toBeEnabled(),
    );

    await runSaved();
    expect(savedRuns).toEqual([4]);
    expect(screen.getByText("Executed saved revision: 4")).toBeInTheDocument();
    expect(screen.queryByText(STALE_SCENARIO)).not.toBeInTheDocument();

    const does = screen.getByLabelText("Does");
    await user.clear(does);
    await user.type(does, "51");
    expect(screen.getByText(STALE_SCENARIO)).toBeInTheDocument();
  });

  it("flags a saved run of a newer revision than the one this editor saved", async () => {
    const { user, scenarios, runSaved } = await renderSavedPlan();
    await user.click(screen.getByRole("button", { name: "Load" }));
    await openSales(user);
    fireEvent.change(screen.getByLabelText("Breed Price Premium Pct"), { target: { value: "0.2" } });
    await user.click(screen.getByRole("button", { name: "Update Plan A" }));
    await waitFor(() => expect(scenarios[0].revision).toBe(4));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Update Plan A" })).toBeEnabled(),
    );

    // Another operator saves revision 5 before this run reaches the server.
    scenarios[0] = scenario({
      id: 1,
      name: "Plan A",
      revision: 5,
      assumptions: { ...scenarios[0].assumptions, herd: { ...DEFAULTS.herd, does: 80 } },
    });
    await runSaved();
    expect(screen.getByText("Executed saved revision: 5")).toBeInTheDocument();
    expect(screen.getByText(STALE_SCENARIO)).toBeInTheDocument();
  });
});

describe("SimulationPage sensitivity ranking", () => {
  // The ranking answers "which assumption can move NPV furthest", so each
  // parameter is measured on the wider of its two swings. Ranking on the
  // narrower one reverses this table exactly.
  it("ranks a parameter by its widest swing, not its narrowest", async () => {
    await runAdHoc({
      runResult: {
        ...RESULT,
        sensitivity: [
          {
            parameter: "conception_rate",
            delta_npv_low: -70000,
            delta_npv_high: 150000,
            label_low: "-10%",
            label_high: "+10%",
          },
          {
            parameter: "feed_price_per_kg",
            delta_npv_low: -80000,
            delta_npv_high: 120000,
            label_low: "-10%",
            label_high: "+10%",
          },
          {
            parameter: "kid_mortality_rate",
            delta_npv_low: -90000,
            delta_npv_high: 100000,
            label_low: "-10%",
            label_high: "+10%",
          },
          {
            parameter: "meat_price_per_kg",
            delta_npv_low: -60000,
            delta_npv_high: 200000,
            label_low: "-10%",
            label_high: "+10%",
          },
        ],
      },
    });

    const rows = within(cardOf("Sensitivity (ΔNPV)")).getAllByRole("row").slice(1);
    expect(rows.map((row) => cells(row)[0].textContent)).toEqual([
      "Meat Price Per Kg",
      "Conception Rate",
      "Feed Price Per Kg",
      "Kid Mortality Rate",
    ]);
    // The widest swing tops the table even though its downside is the mildest
    // of the four.
    expect(cells(rows[0])[1]).toHaveTextContent("-₹60,000");
    expect(cells(rows[0])[2]).toHaveTextContent("₹2,00,000");
    expect(cells(rows[3])[1]).toHaveTextContent("-₹90,000");
  });
});

describe("SimulationPage result provenance", () => {
  // The fingerprint is a 32-character digest: printed in full it swamps the
  // provenance line, so the page shows a 12-character prefix and keeps the
  // whole value in the tooltip for anyone matching it against a backend log.
  it("shows a twelve-character fingerprint prefix and the full digest as its title", async () => {
    await runAdHoc();

    const fingerprint = screen.getByTitle(
      "0123456789abcdef0123456789abcdef",
    ) as HTMLElement;
    expect(fingerprint.textContent).toBe("0123456789ab");
    expect(screen.getByText(/assumptions fingerprint/).textContent).toBe(
      "Model 3.0.0 · assumptions fingerprint 0123456789ab",
    );
  });
});

describe("SimulationPage narrative report", () => {
  it("changes the full report language while preserving its conditional cost facts", async () => {
    const paragraph = "No hired labour is charged: the plan assumes family labour. At the configured ₹6,000/month wage the same attendance would cost about ₹3.60 lakh over the projection — profit is earned on unpaid family work, not the market.";
    registerApiHandlers({ runResult: { ...RESULT, narrative_report: [{
      key: "cost_mix", title: "Where the money goes", paragraphs: [paragraph], figures: {},
    }] } });
    function SwitchLanguage() {
      const { language, setLanguage } = useLanguage();
      return <button onClick={() => setLanguage(language === "en" ? "te" : "en")}>Switch report language</button>;
    }
    const user = userEvent.setup();
    renderWithProviders(<LanguageProvider><SwitchLanguage /><SimulationPage /></LanguageProvider>);
    await screen.findByText("Horizon Months");
    await user.click(screen.getByRole("button", { name: "Run simulation" }));
    await screen.findByText(paragraph);
    const report = cardOf("Report");
    await user.click(screen.getByRole("button", { name: "Switch report language" }));
    expect(within(report).getByRole("heading", { name: "ఖర్చుల వివరాలు" })).toBeInTheDocument();
    const translated = within(report).getByText(/జీతం చెల్లించని కుటుంబ శ్రమ/);
    expect(translated).toHaveTextContent("₹6,000");
    expect(translated).toHaveTextContent("₹3.60 లక్షలు");
    expect(within(report).queryByText(paragraph)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Switch report language" }));
    expect(within(report).getByText(paragraph)).toBeInTheDocument();
  });

  // The verdict badge is driven by a figure the section may simply not carry;
  // a report section without figures is still a section, not a crash.
  it("renders a verdict section that carries no figures, without a badge", async () => {
    await runAdHoc({
      runResult: {
        ...RESULT,
        narrative_report: [
          {
            key: "viability_verdict",
            title: "Viability Verdict",
            paragraphs: ["The unit clears the viability bar."],
          },
          {
            key: "risks",
            title: "Risks",
            paragraphs: ["Meat price swings are the main risk."],
            figures: {},
          },
        ],
      },
    });

    const report = cardOf("Report");
    expect(within(report).getByText("Viability Verdict")).toBeInTheDocument();
    expect(
      within(report).getByText("The unit clears the viability bar."),
    ).toBeInTheDocument();
    expect(within(report).getByText("Risks")).toBeInTheDocument();
    expect(within(report).queryByText("VIABLE")).not.toBeInTheDocument();
  });
});

describe("SimulationPage save dialog", () => {
  it("refuses a name of only spaces and closes on the dialog's own dismiss", async () => {
    const user = await renderLoaded();

    await user.click(screen.getByRole("button", { name: "Save as scenario" }));
    const dialog = await screen.findByRole("dialog");
    const save = within(dialog).getByRole("button", { name: "Save scenario" });
    const name = within(dialog).getByLabelText(/^Name/);
    expect(save).toBeDisabled();

    // Whitespace is not a name: the payload would carry an empty one.
    await user.type(name, "   ");
    expect(name).toHaveValue("   ");
    expect(save).toBeDisabled();

    await user.type(name, "Base plan");
    expect(save).toBeEnabled();

    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });
});

describe("SimulationPage uncertainty checkpoints", () => {
  async function runMonteCarlo(overrides: Record<string, unknown>) {
    const user = await renderLoaded({
      runResult: { ...RESULT, monte_carlo: monteCarlo(overrides) },
    });
    await user.click(screen.getByRole("checkbox", { name: "Monte Carlo" }));
    await user.click(screen.getByRole("button", { name: "Run simulation" }));
    expect(
      await screen.findByText("Annual uncertainty checkpoints"),
    ).toBeInTheDocument();
    return screen.getByText("Annual uncertainty checkpoints")
      .parentElement as HTMLElement;
  }

  // The two bands are separate arrays on the wire. Checkpointing past the
  // shorter one prints em dashes for cash the run never projected, so the
  // table stops at the last month both bands describe.
  it("checkpoints only the months both percentile bands cover", async () => {
    const bands = await runMonteCarlo({
      herd_percentiles: band(24, 40, 1),
      liquidity_percentiles: band(14, -10000, 1000),
      cash_percentiles: band(14, -10000, 1000),
    });

    const rows = within(bands).getAllByRole("row").slice(1);
    expect(rows.map((row) => cells(row)[0].textContent)).toEqual(["1", "12", "14"]);
    expect(cells(rows[2]).map((cell) => cell.textContent)).toEqual([
      "14",
      "53.0",
      "55.0",
      "57.0",
      "₹3,000",
      "₹5,000",
      "₹7,000",
    ]);
  });

  it("lists no checkpoints at all when the percentile bands are empty", async () => {
    const bands = await runMonteCarlo({
      herd_percentiles: band(0, 40, 1),
      liquidity_percentiles: band(0, -10000, 1000),
      cash_percentiles: band(0, -10000, 1000),
    });

    // Header only: month 0 and a negative last index are not checkpoints.
    expect(within(bands).getAllByRole("row")).toHaveLength(1);
    expect(within(bands).queryByRole("cell")).not.toBeInTheDocument();
  });

  // Unmeasurable DSCR coverage (no principal-repaying year in any run) is
  // null on the wire — rendered as an em dash with the neutral tone, exactly
  // like the nullable deterministic DSCR cards, never a green "0.0%"
  // (2026-10-01 audit, 08-H1). The tone is asserted on StatCard's semantic
  // data-tone attribute: pre-fix, null fell through `null > 0` to the
  // "success" tint — a green card for an unmeasurable risk.
  it("renders an unmeasurable DSCR breach probability as an em dash", async () => {
    const user = await renderLoaded({
      runResult: { ...RESULT, monte_carlo: monteCarlo({ prob_dscr_below_one: null }) },
    });
    await user.click(screen.getByRole("checkbox", { name: "Monte Carlo" }));
    await user.click(screen.getByRole("button", { name: "Run simulation" }));
    const label = await screen.findByText("P(DSCR < 1)");
    // Climb from the label to THIS card: the smallest ancestor that still
    // owns the label AND the icon span carrying the semantic data-tone.
    let card = label.parentElement;
    while (
      card &&
      !(card.querySelector("[data-tone]") && card.textContent?.includes("P(DSCR < 1)"))
    ) {
      card = card.parentElement;
    }
    expect(card?.textContent).toContain("—");
    expect(card?.textContent).not.toContain("0.0%");
    expect(card?.querySelector("[data-tone]")?.getAttribute("data-tone")).toBe(
      "default",
    );
  });
});

describe("SimulationPage optimization alternatives", () => {
  it("lists a repeated alternative decision set once", async () => {
    const repeated = { starting_does: 70, starting_bucks: 4 };
    const user = await renderLoaded({
      runResult: {
        ...RESULT,
        optimization: {
          objective: "balanced",
          evaluated_candidates: 24,
          feasible_candidates: 4,
          baseline: candidate({ rank: 0 }),
          recommended: candidate({ rank: 1, starting_does: 60, npv: 310000 }),
          // The optimizer can evaluate the same decision set twice under
          // different perturbations; the table describes decision sets.
          alternatives: [
            candidate({ rank: 2, ...repeated, npv: 280000 }),
            candidate({ rank: 3, ...repeated, npv: 280000 }),
          ],
        },
      },
    });
    await user.click(screen.getByRole("checkbox", { name: "Optimization" }));
    await user.click(screen.getByRole("button", { name: "Run simulation" }));
    expect(
      await screen.findByRole("columnheader", { name: "Decision set" }),
    ).toBeInTheDocument();

    const table = screen
      .getByRole("columnheader", { name: "Decision set" })
      .closest("table") as HTMLElement;
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => cells(row)[0].textContent)).toEqual([
      "Baseline",
      "Recommended",
      "Alternative 2",
    ]);
    expect(cells(rows[2])[2].textContent).toBe("70 / 4 / 100");
  });
});

describe("SimulationPage comparison table", () => {
  // The comparison endpoint answers with a scenario list and a result list.
  // A result the scenario list does not name still belongs in the table —
  // dropping the column, or indexing blindly into the names, loses figures
  // the farmer asked for.
  it("keeps a result column the compare payload never names", async () => {
    const scenarios = [
      scenario({ id: 1, name: "Plan A" }),
      scenario({ id: 2, name: "Plan B" }),
    ];
    const user = await renderLoaded({ scenarios });
    server.use(
      http.get("/api/simulation/scenarios/compare", () =>
        HttpResponse.json({
          scenarios,
          results: [
            RESULT,
            { ...RESULT, metrics: { ...RESULT.metrics, npv: -12000 } },
            { ...RESULT, metrics: { ...RESULT.metrics, npv: 987654 } },
          ],
        }),
      ),
    );

    await user.click(screen.getByLabelText("Compare Plan A"));
    await user.click(screen.getByLabelText("Compare Plan B"));
    await user.click(screen.getByRole("button", { name: "Compare selected" }));

    const comparison = (await screen.findByText("Comparison"))
      .parentElement as HTMLElement;
    expect(
      within(comparison)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Metric", "Plan A", "Plan B"]);
    const npvRow = within(comparison).getByText("NPV").closest("tr") as HTMLElement;
    expect(cells(npvRow).map((cell) => cell.textContent)).toEqual([
      "NPV",
      "₹2,34,567",
      "-₹12,000",
      "₹9,87,654",
    ]);
  });
});

describe("SimulationPage late loader ordering", () => {
  // The same forward-only rule holds for the editor itself: two whole-editor
  // loads while a herd snapshot is in flight leave nothing for it to land in.
  it("discards a herd snapshot after the editor was reloaded twice", async () => {
    const user = await renderLoaded({
      scenarios: [
        scenario({
          id: 5,
          name: "Expansion",
          assumptions: { ...DEFAULTS, herd: { ...DEFAULTS.herd, does: 99 } },
        }),
      ],
    });
    let releaseSnapshot!: () => void;
    server.use(
      http.get(
        "/api/simulation/herd-snapshot",
        () =>
          new Promise<Response>((resolve) => {
            releaseSnapshot = () => resolve(HttpResponse.json(SNAPSHOT));
          }),
      ),
    );

    await user.click(screen.getByRole("button", { name: "Use current herd" }));
    await waitFor(() => expect(releaseSnapshot).toBeTypeOf("function"));

    await user.click(screen.getByRole("button", { name: "Load defaults" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Load defaults" })).toBeEnabled(),
    );
    await user.click(screen.getByRole("button", { name: "Load" }));
    expect(screen.getByLabelText("Does")).toHaveValue(99);

    releaseSnapshot();
    await waitFor(() =>
      expect(toastMocks.error).toHaveBeenCalledWith(STALE_SNAPSHOT),
    );
    expect(screen.getByLabelText("Does")).toHaveValue(99);
    expect(screen.getByText("Editing scenario: Expansion")).toBeInTheDocument();
  });
});

describe("SimulationPage horizon presets", () => {
  // Each preset replaces whatever is in the horizon field, including a draft
  // the field itself rejected — otherwise the second preset leaves a refused
  // number on screen while the payload carries something else entirely.
  it("replaces a rejected horizon draft for every preset in turn", async () => {
    const user = await renderLoaded();
    const horizon = () => screen.getByLabelText("Horizon Months");

    await user.clear(horizon());
    await user.type(horizon(), "999");
    expect(screen.getByText("Must be at most 240.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "5 yr" }));
    expect(horizon()).toHaveValue(60);
    expect(screen.queryByText("Must be at most 240.")).not.toBeInTheDocument();

    await user.clear(horizon());
    await user.type(horizon(), "999");
    expect(screen.getByText("Must be at most 240.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "10 yr" }));
    expect(horizon()).toHaveValue(120);
    expect(screen.queryByText("Must be at most 240.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run simulation" })).toBeEnabled();
  });
});
