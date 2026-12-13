/**
 * planning-15 (independent tester): a fresh result must not be flagged stale
 * just because the server tidies the inputs it ran, and a real edit must
 * still be flagged. These cases aim at what the implementer's tests leave
 * open:
 * - real value <-> null edits made through the editor after a run (a cleared
 *   per-head price, ₹0 typed into an auto price, cleared confirmed festival
 *   dates), which the null-dropping identity must never hide;
 * - an edit made while the run (or a scenario Update) is still in flight;
 * - the saved-revision alias staying with its own scenario;
 * - the run-option branch of the staleness check;
 * - the Telugu banner.
 *
 * The /run handler answers with an echo built the way the backend serializes
 * its validated model (no exclude_none), so every optional key comes back
 * spelled as null. backend/tests/test_planning_15_independent.py pins those
 * server facts through the real API.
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

const STALE_EDITOR = /These results do not match the current editor assumptions/;
const STALE_SCENARIO = /These results do not match the current saved scenario/;
const STALE_EDITOR_TE = /ప్రస్తుత ఎడిటర్ అంచనాలు లేదా అమలు ఎంపికలతో సరిపోలడం లేదు/;

/** Defaults the way GET /api/simulation/defaults spells them: the 2026-08
 * Osmanabadi preset's Bakrid chain over 120 months and every optional key
 * present as null. */
const DEFAULTS = {
  meta: { horizon_months: 120, start_year_month: "2026-08" },
  herd: { does: 50, bucks: 2, foundation_flock_state: "open" },
  sales: {
    meat_price_per_kg: 370,
    breed_price_premium_pct: 0,
    monthly_meat_price_multipliers: Array(12).fill(1),
    festival_sale_months: [10, 22, 33, 45, 57, 68, 80, 91, 103, 115],
    festival_date_overrides: null,
    festival_date_source: null,
  },
  finance: { interest_rate_annual: 0.11 },
} as SimulationAssumptions;

function monthRow(month: number) {
  return {
    month, calendar_month: month, f_kids: 0, f_weaners: 0, f_growers: 0, open_does: 50,
    pregnant_does: 0, lactating_does: 0, m_kids: 0, m_weaners: 0, m_growers: 0, bucks: 2,
    total_herd: 52, births: 0, deaths: 0, sales_head: 0, sales_revenue: 0, meat_price_per_kg: 370,
    culls_head: 0, cull_revenue: 0, milk_revenue: 0, manure_revenue: 0, purchases_head: 0,
    purchase_cost: 0, feed_green_kg: 0, feed_homegrown_green_kg: 0, feed_purchased_green_kg: 0,
    feed_dry_kg: 0, feed_concentrate_kg: 0, feed_cost: 4000, vet_cost: 500, labour_cost: 2000,
    insurance_cost: 100, misc_cost: 400, selling_cost: 0, depreciation: 0, tax: 0,
    terminal_value: 0, debt_service: 0, net_cash_flow: -7000, cumulative_cash_flow: -7000,
    cash_balance: 43000, fodder_surplus_kg: 0, fodder_stock_kg_dm: 0, fodder_waste_kg_dm: 0,
  };
}

const RESULT = {
  months: [monthRow(1), monthRow(2)],
  annual_pl: [],
  metrics: {
    project_cost: 500000, loan_amount: 250000, subsidy_amount: 0, equity: 250000, npv: 234567,
    irr: 0.18, mirr: 0.16, bcr: 1.42, dscr_per_year: [1.8], avg_dscr: 1.8, min_dscr: 1.8,
    payback_month: 30, break_even_meat_price_per_kg: 320, peak_capacity_head: 58,
    terminal_value: 150000, tax_total: 0, accounting_profit_total: 25000,
    minimum_cash_balance: 43000, minimum_cash_month: 1, additional_working_capital_required: 0,
    operating_margin: 0.25,
  },
  amortization: [],
  feed_summary: {
    annual_green_kg: [], annual_homegrown_green_kg: [], annual_purchased_green_kg: [],
    annual_dry_kg: [], annual_concentrate_kg: [], annual_feed_cost: [],
    annual_fodder_waste_kg_dm: [], land_requirement_acres: 0, fodder_deficit_months: 0,
    peak_fodder_stock_kg_dm: 0,
  },
  project_cost_breakdown: {
    shed_cost: 200000, equipment_cost: 50000, stock_cost: 200000, working_capital: 50000,
    capacity_places: 58, capacity_basis: "projected_peak", projected_peak_head: 52.4,
  },
  terminal_value_breakdown: {
    livestock: 100000, shed: 30000, equipment: 5000, working_capital: 15000, total: 150000,
  },
  model_version: "3.0.0",
  assumptions_fingerprint: "0123456789abcdef0123456789abcdef",
  metric_explanations: [],
  narrative_report: [],
  monte_carlo: null,
  sensitivity: null,
  optimization: null,
};

/** The backend's tidy-up of a posted assumption set
 * (backend/app/simulation/assumptions.py), written independently of the
 * implementer's mimic:
 * - optional keys the editor left out come back as null (pydantic default
 *   None, serialized without exclude_none): event price_per_head/age_months,
 *   festival_date_overrides/festival_date_source;
 * - confirmed dates are sorted and festival_sale_months is recomputed from
 *   them: month = (year − start_year) × 12 + month − start_month + 1, kept
 *   when inside 1..horizon (a 2026-08 start puts 2027-05-27 at month 10);
 * - a breed premium is folded into the meat price and reset to 0. */
function echoLikeServer(sent: SimulationAssumptions): SimulationAssumptions {
  const echo = structuredClone(sent);
  echo.events = (echo.events ?? []).map((event) => ({
    ...event,
    price_per_head: event.price_per_head ?? null,
    age_months: event.age_months ?? null,
  }));
  const sales = { ...echo.sales! };
  sales.festival_date_overrides = sales.festival_date_overrides ?? null;
  sales.festival_date_source = sales.festival_date_source ?? null;
  if (sales.festival_date_overrides !== null) {
    const [startYear, startMonth] = echo.meta!.start_year_month!.split("-").map(Number);
    const horizon = echo.meta!.horizon_months!;
    sales.festival_date_overrides = [...sales.festival_date_overrides].sort();
    const months = new Set<number>();
    for (const iso of sales.festival_date_overrides) {
      const [year, month] = iso.split("-").map(Number);
      const index = (year - startYear) * 12 + month - startMonth + 1;
      if (index >= 1 && index <= horizon) months.add(index);
    }
    sales.festival_sale_months = [...months].sort((a, b) => a - b);
  }
  if (sales.breed_price_premium_pct) {
    sales.meat_price_per_kg = sales.meat_price_per_kg! * (1 + sales.breed_price_premium_pct);
    sales.breed_price_premium_pct = 0;
  }
  echo.sales = sales;
  return echo;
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
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-02T00:00:00Z",
    ...overrides,
  };
}

type ScenarioRow = ReturnType<typeof scenario>;

/** A release valve for a request the test wants to hold in flight. */
function gate() {
  let open!: () => void;
  const opened = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { opened, open };
}

/** Render the page with DEFAULTS, a scenario list read live from `scenarios`,
 * a /run that echoes like the server, and (optionally) a gate on /run. */
async function renderPage(
  options: { scenarios?: ScenarioRow[]; holdRun?: Promise<void>; telugu?: boolean } = {},
) {
  const scenarios = options.scenarios ?? [];
  const runs: SimulationAssumptions[] = [];
  server.use(
    permissionsHandler(["simulation.view", "simulation.manage"]),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(DEFAULTS)),
    http.get("/api/simulation/scenarios", ({ request }) => {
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
    http.post("/api/simulation/run", async ({ request }) => {
      const body = (await request.json()) as { assumptions: SimulationAssumptions };
      runs.push(body.assumptions);
      const number = runs.length;
      if (options.holdRun) await options.holdRun;
      return HttpResponse.json({
        ...RESULT,
        assumptions_fingerprint: `editor-run-${number}`,
        executed_assumptions: echoLikeServer(body.assumptions),
      });
    }),
  );
  const user = userEvent.setup();
  function SwitchLanguage() {
    const { language, setLanguage } = useLanguage();
    return (
      <button onClick={() => setLanguage(language === "en" ? "te" : "en")}>Switch language</button>
    );
  }
  renderWithProviders(
    <LanguageProvider>
      <SwitchLanguage />
      <SimulationPage />
    </LanguageProvider>,
  );
  expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
  if (options.telugu) await user.click(screen.getByRole("button", { name: "Switch language" }));
  return { user, runs, scenarios };
}

async function clickRunAndWait(
  user: ReturnType<typeof userEvent.setup>,
  runNumber: number,
  runLabel = "Run simulation",
) {
  await user.click(screen.getByRole("button", { name: runLabel }));
  expect(await screen.findByTitle(`editor-run-${runNumber}`)).toBeInTheDocument();
}

async function replaceNumber(user: ReturnType<typeof userEvent.setup>, input: HTMLElement, value: string) {
  await user.clear(input);
  await user.type(input, value);
}

describe("planning-15 independent: an ad-hoc result is current exactly while the editor holds what ran", () => {
  it("the finding's scenario: buy 10 does in month 12 and Run reads as current; an edit flags it and undoing it clears it", async () => {
    const { user, runs } = await renderPage();
    await user.click(screen.getByRole("button", { name: "Add event" }));
    await clickRunAndWait(user, 1);

    expect(runs[0].events).toEqual([
      { month: 12, kind: "purchase", animal_class: "doe", count: 10, price_per_head: null, age_months: null },
    ]);
    expect(screen.getByText("Source: Current editor assumptions")).toBeInTheDocument();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    const count = screen.getByLabelText("Count");
    await replaceNumber(user, count, "12");
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
    // Undoing the edit brings back exactly what ran: the result is current.
    await replaceNumber(user, count, "10");
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    // A repeat run of the same assumptions stays current and replaces the first.
    await clickRunAndWait(user, 2);
    expect(screen.queryByTitle("editor-run-1")).not.toBeInTheDocument();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
    expect(runs[1]).toEqual(runs[0]);
  });

  it("flags a per-head price cleared back to auto after the run (a real value becoming null)", async () => {
    const { user, runs } = await renderPage();
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const price = screen.getByLabelText("Price per head");
    await replaceNumber(user, price, "8000");
    await clickRunAndWait(user, 1);
    expect(runs[0].events?.[0]).toMatchObject({ price_per_head: 8000, age_months: null });
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    await user.clear(price);
    expect(price).toHaveValue(null);
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();

    await user.type(price, "8000");
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
  });

  it("flags ₹0 typed into an auto-priced event after the run (free animals are not the default valuation)", async () => {
    const { user, runs } = await renderPage();
    await user.click(screen.getByRole("button", { name: "Add event" }));
    await clickRunAndWait(user, 1);
    expect(runs[0].events?.[0]).toHaveProperty("price_per_head", null);
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("Price per head"), "0");
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
  });

  it("flags confirmed festival dates cleared after the run, and is current again when they are retyped", async () => {
    const { user, runs } = await renderPage();
    await user.click(screen.getByText("Sales"));
    const dates = screen.getByLabelText("Confirmed festival dates (optional)");
    fireEvent.change(dates, { target: { value: "2028-05-16, 2027-05-27" } });
    await clickRunAndWait(user, 1);
    // The editor sends its own sorted list; the server recomputes the months.
    expect(runs[0].sales?.festival_date_overrides).toEqual(["2027-05-27", "2028-05-16"]);
    expect(echoLikeServer(runs[0]).sales?.festival_sale_months).toEqual([10, 22]);
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    fireEvent.change(dates, { target: { value: "" } });
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();

    fireEvent.change(dates, { target: { value: "2027-05-27, 2028-05-16" } });
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
  });

  it("flags an edit made while the run was in flight once the result lands", async () => {
    const hold = gate();
    const { user, runs } = await renderPage({ holdRun: hold.opened });
    await user.click(screen.getByRole("button", { name: "Add event" }));
    await user.click(screen.getByRole("button", { name: "Run simulation" }));
    await waitFor(() => expect(runs).toHaveLength(1));

    // The editor stays editable while the request is out.
    await replaceNumber(user, screen.getByLabelText("Does"), "51");
    hold.open();
    expect(await screen.findByTitle("editor-run-1")).toBeInTheDocument();
    expect(runs[0].herd?.does).toBe(50);
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();

    // Running what the editor now holds clears it.
    await clickRunAndWait(user, 2);
    expect(runs[1].herd?.does).toBe(51);
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
  });

  it("still flags a run-option change on a fresh result, and switching it back clears it", async () => {
    const { user } = await renderPage();
    await user.click(screen.getByRole("button", { name: "Add event" }));
    await clickRunAndWait(user, 1);
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    await user.click(screen.getByRole("checkbox", { name: "Monte Carlo" }));
    expect(screen.getByText(STALE_EDITOR)).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Monte Carlo" }));
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
  });

  it("in Telugu: an added event and Run read as current, and a real edit shows the Telugu banner", async () => {
    const { user } = await renderPage({ telugu: true });
    await user.click(screen.getByRole("button", { name: "సంఘటన జోడించండి" }));
    await clickRunAndWait(user, 1, "అనుకరణ నడపండి");
    expect(screen.queryByText(STALE_EDITOR_TE)).not.toBeInTheDocument();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();

    await replaceNumber(user, screen.getByLabelText("సంఖ్య"), "11");
    expect(screen.getByText(STALE_EDITOR_TE)).toBeInTheDocument();
    expect(screen.queryByText(STALE_EDITOR)).not.toBeInTheDocument();
  });
});

describe("planning-15 independent: the saved-revision alias", () => {
  /** PATCH stores the tidied form and bumps the revision, as update_scenario
   * does (model_dump_json of the validated model); a saved run executes the
   * stored revision and reports it. */
  function registerScenarioWrites(scenarios: ScenarioRow[], holdPatch?: Promise<void>) {
    const savedRuns: { id: number; revision: number }[] = [];
    server.use(
      http.patch("/api/simulation/scenarios/:id", async ({ request, params }) => {
        const id = Number(params.id);
        const body = (await request.json()) as {
          assumptions: SimulationAssumptions;
          expected_revision: number;
        };
        if (holdPatch) await holdPatch;
        const index = scenarios.findIndex((row) => row.id === id);
        scenarios[index] = {
          ...scenarios[index],
          assumptions: echoLikeServer(body.assumptions),
          revision: body.expected_revision + 1,
        };
        return HttpResponse.json(scenarios[index]);
      }),
      http.post("/api/simulation/scenarios/:id/run", ({ params }) => {
        const row = scenarios.find((item) => item.id === Number(params.id))!;
        savedRuns.push({ id: row.id, revision: row.revision });
        return HttpResponse.json({
          ...RESULT,
          assumptions_fingerprint: `saved-run-${savedRuns.length}`,
          executed_assumptions: row.assumptions,
          executed_scenario_revision: row.revision,
        });
      }),
    );
    return savedRuns;
  }

  function rowOf(name: string): HTMLElement {
    return screen.getByText(name).closest("tr") as HTMLElement;
  }

  async function runSaved(user: ReturnType<typeof userEvent.setup>, name: string, runNumber: number) {
    await user.click(within(rowOf(name)).getByRole("button", { name: "Run" }));
    expect(await screen.findByTitle(`saved-run-${runNumber}`)).toBeInTheDocument();
  }

  it("belongs to the scenario it was saved for, never to another scenario at the same revision", async () => {
    const rows = [
      scenario({ id: 1, name: "Plan A", revision: 3 }),
      scenario({
        id: 2,
        name: "Plan B",
        revision: 4,
        assumptions: { ...DEFAULTS, herd: { ...DEFAULTS.herd, does: 60 } },
      }),
    ];
    const { user, scenarios } = await renderPage({ scenarios: rows });
    const savedRuns = registerScenarioWrites(scenarios);

    // Plan A: premium 20% → Update stores the folded price as revision 4.
    await user.click(within(rowOf("Plan A")).getByRole("button", { name: "Load" }));
    await user.click(screen.getByText("Sales"));
    fireEvent.change(screen.getByLabelText("Breed Price Premium Pct"), { target: { value: "0.2" } });
    await user.click(screen.getByRole("button", { name: "Update Plan A" }));
    await waitFor(() => expect(scenarios[0].revision).toBe(4));
    await waitFor(() => expect(screen.getByRole("button", { name: "Update Plan A" })).toBeEnabled());

    // Plan B (also at revision 4) loaded, then edited until the editor holds
    // exactly the payload Plan A was updated with — unsaved for Plan B.
    await user.click(within(rowOf("Plan B")).getByRole("button", { name: "Load" }));
    expect(screen.getByText("Editing scenario: Plan B")).toBeInTheDocument();
    await replaceNumber(user, screen.getByLabelText("Does"), "50");
    fireEvent.change(screen.getByLabelText("Breed Price Premium Pct"), { target: { value: "0.2" } });

    await runSaved(user, "Plan B", 1);
    expect(savedRuns).toEqual([{ id: 2, revision: 4 }]);
    expect(screen.getByText("Executed saved revision: 4")).toBeInTheDocument();
    // The run executed Plan B's 60 does; the editor's unsaved 50 does are not it.
    expect(screen.getByText(STALE_SCENARIO)).toBeInTheDocument();

    // The alias still serves Plan A itself.
    await user.click(within(rowOf("Plan A")).getByRole("button", { name: "Load" }));
    await runSaved(user, "Plan A", 2);
    expect(savedRuns[1]).toEqual({ id: 1, revision: 4 });
    expect(screen.queryByText(STALE_SCENARIO)).not.toBeInTheDocument();
  });

  it("records the payload that was sent, not an edit made while the Update was in flight", async () => {
    const hold = gate();
    const { user, scenarios } = await renderPage({ scenarios: [scenario({ id: 1, name: "Plan A", revision: 3 })] });
    const savedRuns = registerScenarioWrites(scenarios, hold.opened);

    await user.click(within(rowOf("Plan A")).getByRole("button", { name: "Load" }));
    await user.click(screen.getByText("Sales"));
    const premium = screen.getByLabelText("Breed Price Premium Pct");
    fireEvent.change(premium, { target: { value: "0.2" } });
    await user.click(screen.getByRole("button", { name: "Update Plan A" }));
    // A further edit lands before the server answers; it was never saved.
    fireEvent.change(premium, { target: { value: "0.25" } });
    hold.open();
    await waitFor(() => expect(scenarios[0].revision).toBe(4));
    expect(scenarios[0].assumptions.sales?.meat_price_per_kg).toBeCloseTo(370 * 1.2, 9);
    await waitFor(() => expect(screen.getByRole("button", { name: "Update Plan A" })).toBeEnabled());

    await runSaved(user, "Plan A", 1);
    expect(savedRuns).toEqual([{ id: 1, revision: 4 }]);
    expect(screen.getByText(STALE_SCENARIO)).toBeInTheDocument();

    // Back to exactly what was saved: the saved run describes the editor again.
    fireEvent.change(premium, { target: { value: "0.2" } });
    expect(screen.queryByText(STALE_SCENARIO)).not.toBeInTheDocument();
  });
});
