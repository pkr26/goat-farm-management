/**
 * Simulation editor: the Bakrid festival months (planning-01).
 *
 * sales.festival_sale_months counts months from the start month. The server
 * keeps sales.festival_months_anchor, the start month an embedded-calendar
 * list was worked out for, and works an anchored list out again for the run's
 * own start month and horizon; null marks the user's own list. The editor
 * shows the calendar's list read-only as calendar months (Customize copies it
 * as the user's own), keeps the user's own months on the same calendar months
 * when the start month moves, never refuses a month past the horizon (the
 * server leaves it out of the run, fe-simulation-planner-5), and offers Reset
 * to the calendar.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import SimulationPage from "./page";

const toastMocks = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMocks }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/simulation",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

// The preset as GET /api/simulation/defaults serves it: the Bakrid list for
// its own 2026-08 start (Bakrid 17 May 2027 is month 10, 5 May 2028 month 22,
// 24 Apr 2029 month 33, ...) and the anchor naming that start.
const PRESET_MONTHS = [10, 22, 33, 45, 57, 68, 80, 91, 103, 115];
const DEFAULTS = {
  meta: { horizon_months: 120, start_year_month: "2026-08" },
  herd: { does: 50, bucks: 2 },
  sales: {
    festival_sale_months: PRESET_MONTHS,
    festival_months_anchor: "2026-08",
    festival_date_overrides: null,
    festival_date_source: null,
  },
};

function ownList(months: number[], start = "2026-08") {
  return {
    ...DEFAULTS,
    meta: { ...DEFAULTS.meta, start_year_month: start },
    sales: { ...DEFAULTS.sales, festival_sale_months: months, festival_months_anchor: null },
  };
}

const RESULT = {
  months: [],
  annual_pl: [],
  metrics: {
    project_cost: 500000,
    loan_amount: 250000,
    subsidy_amount: 0,
    equity: 250000,
    npv: 234567,
    irr: 0.18,
    mirr: 0.16,
    bcr: 1.42,
    dscr_per_year: [1.8],
    avg_dscr: 1.8,
    min_dscr: 1.55,
    payback_month: 30,
    break_even_meat_price_per_kg: 320,
    peak_capacity_head: 58,
    terminal_value: 150000,
    tax_total: 0,
    accounting_profit_total: 25000,
    minimum_cash_balance: 43000,
    minimum_cash_month: 14,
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
  model_version: "3.5.0",
  assumptions_fingerprint: "0123456789abcdef0123456789abcdef",
  metric_explanations: [],
  narrative_report: [],
  monte_carlo: null,
  sensitivity: null,
  optimization: null,
};

type Sales = {
  festival_sale_months?: number[] | null;
  festival_months_anchor?: string | null;
  festival_date_overrides?: string[] | null;
};
type RunBody = { assumptions: { meta?: { horizon_months?: number }; sales?: Sales } };

function scenarioRow(id: number, name: string, assumptions: unknown) {
  return {
    id,
    farm_id: 1,
    name,
    notes: "",
    assumptions,
    revision: 1,
    valid: true,
    validation_error: null,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-02T00:00:00Z",
  };
}

async function renderLoaded(
  defaults: Record<string, unknown> = DEFAULTS,
  scenarios: ReturnType<typeof scenarioRow>[] = [],
) {
  const runs: RunBody[] = [];
  server.use(
    permissionsHandler(["simulation.view", "simulation.manage"]),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(defaults)),
    http.get("/api/simulation/scenarios", () =>
      HttpResponse.json({ items: scenarios, total: scenarios.length, limit: 20, offset: 0 }),
    ),
    http.post("/api/simulation/run", async ({ request }) => {
      runs.push((await request.json()) as RunBody);
      return HttpResponse.json(RESULT);
    }),
  );
  const user = userEvent.setup();
  renderWithProviders(<SimulationPage />, createTestQueryClient());
  expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
  await user.click(screen.getByText("Sales"));
  const runButton = () => screen.getByRole("button", { name: "Run simulation" });
  async function run(): Promise<RunBody> {
    const before = runs.length;
    await user.click(runButton());
    await waitFor(() => expect(runs).toHaveLength(before + 1));
    return runs[runs.length - 1];
  }
  return { user, runs, run, runButton };
}

const startMonth = () => screen.getByLabelText("Start Year Month");
const festivalList = () => screen.getByLabelText(/Festival Sale Months/);

describe("SimulationPage Bakrid festival months", () => {
  it("shows the embedded calendar read-only, as the calendar months it prices", async () => {
    await renderLoaded();
    const auto = screen.getByTestId("festival-months-auto");
    expect(auto).toHaveTextContent("Auto – Bakrid calendar");
    expect(auto).toHaveTextContent(
      "Bakrid months: May 2027, May 2028, Apr 2029, Apr 2030, Apr 2031, Mar 2032, Mar 2033, " +
        "Feb 2034, Feb 2035, Feb 2036",
    );
    // No box to type into: the server owns this list.
    expect(screen.queryByLabelText(/Festival Sale Months/)).not.toBeInTheDocument();
    expect(screen.getByTestId("festival-months-customize")).toBeInTheDocument();
  });

  it("keeps Run enabled on the 5 yr preset, and lets the server re-derive the list", async () => {
    // fe-simulation-planner-5: the defaults' months run to 115; the old
    // horizon ceiling refused them the moment '5 yr' was clicked.
    const { user, run, runButton } = await renderLoaded();
    await user.click(screen.getByRole("button", { name: "5 yr" }));
    expect(screen.queryByText(/Festival sale months must be/)).not.toBeInTheDocument();
    expect(runButton()).toBeEnabled();
    const body = await run();
    expect(body.assumptions.meta?.horizon_months).toBe(60);
    // Sent as the calendar's list with its anchor: the server works it out
    // for 60 months.
    expect(body.assumptions.sales?.festival_sale_months).toEqual(PRESET_MONTHS);
    expect(body.assumptions.sales?.festival_months_anchor).toBe("2026-08");
    // The chip shows only the Bakrid months inside the 5-year window.
    expect(screen.getByTestId("festival-months-auto")).toHaveTextContent(
      "Bakrid months: May 2027, May 2028, Apr 2029, Apr 2030, Apr 2031",
    );
  });

  it("sends the calendar's list unchanged when the start month moves; Customize re-counts it", async () => {
    // be-simulation-economics-1: from 2026-11 the real Bakrid months are
    // months 7, 19, 30, ... The editor does not rewrite the calendar's list:
    // its anchor tells the server to work it out for 2026-11.
    const { user, run } = await renderLoaded();
    fireEvent.change(startMonth(), { target: { value: "2026-11" } });
    const moved = await run();
    expect(moved.assumptions.sales?.festival_sale_months).toEqual(PRESET_MONTHS);
    expect(moved.assumptions.sales?.festival_months_anchor).toBe("2026-08");

    await user.click(screen.getByTestId("festival-months-customize"));
    // Each month re-counted from 2026-11: 10 - 3 = 7, 22 - 3 = 19, ...
    expect(festivalList()).toHaveValue("7, 19, 30, 42, 54, 65, 77, 88, 100, 112");
    expect(screen.getByTestId("festival-months-calendar")).toHaveTextContent(
      "Calendar months: May 2027, May 2028, Apr 2029",
    );
    const own = await run();
    expect(own.assumptions.sales?.festival_sale_months).toEqual([
      7, 19, 30, 42, 54, 65, 77, 88, 100, 112,
    ]);
    expect(own.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("marks a typed list as the user's own", async () => {
    // A list without the anchor key (a document older than the key) is the
    // user's own here; typing sends an explicit null so the server never
    // re-derives what the user wrote.
    const legacy = {
      ...DEFAULTS,
      sales: { festival_sale_months: [10, 22], festival_date_overrides: null },
    };
    const { user, run } = await renderLoaded(legacy);
    await user.clear(festivalList());
    await user.type(festivalList(), "10");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([10]);
    expect(body.assumptions.sales).toHaveProperty("festival_months_anchor", null);
  });

  it("keeps the user's own months on the same calendar months when the start month moves", async () => {
    // [10, 22] from 2026-08 are May 2027 and May 2028.
    const { run } = await renderLoaded(ownList([10, 22]));
    expect(screen.getByTestId("festival-months-calendar")).toHaveTextContent(
      "Calendar months: May 2027, May 2028",
    );
    fireEvent.change(startMonth(), { target: { value: "2026-11" } });
    expect(festivalList()).toHaveValue("7, 19");
    expect(screen.getByTestId("festival-months-calendar")).toHaveTextContent(
      "Calendar months: May 2027, May 2028",
    );
    // From 2027-06 May 2027 falls before the plan: only May 2028 (month 12).
    fireEvent.change(startMonth(), { target: { value: "2027-06" } });
    expect(festivalList()).toHaveValue("12");
    // A half-typed month changes nothing, and moving back restores May 2027.
    fireEvent.change(startMonth(), { target: { value: "" } });
    expect(festivalList()).toHaveValue("12");
    fireEvent.change(startMonth(), { target: { value: "2026-08" } });
    expect(festivalList()).toHaveValue("10, 22");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([10, 22]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("leaves a month past the horizon out of the run instead of refusing it", async () => {
    const { run, runButton } = await renderLoaded(ownList([10, 130]));
    expect(screen.queryByText(/Festival sale months must be/)).not.toBeInTheDocument();
    expect(festivalList()).not.toHaveAttribute("aria-invalid");
    expect(screen.getByTestId("festival-months-past-horizon")).toHaveTextContent(
      "Months past the horizon are left out of this run: 130.",
    );
    expect(runButton()).toBeEnabled();
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([10, 130]);
  });

  it("still refuses duplicates and months before month 1", async () => {
    const { user, runButton } = await renderLoaded(ownList([10, 10]));
    expect(
      screen.getByText("Festival sale months must not contain duplicates."),
    ).toBeInTheDocument();
    expect(runButton()).toBeDisabled();
    await user.clear(festivalList());
    await user.type(festivalList(), "0");
    expect(festivalList()).toHaveAttribute("aria-invalid", "true");
    expect(runButton()).toBeDisabled();
  });

  it("hands the list back to the Bakrid calendar on Reset, even from an invalid draft", async () => {
    const { user, run, runButton } = await renderLoaded(ownList([10, 22]));
    await user.clear(festivalList());
    await user.type(festivalList(), "x");
    expect(runButton()).toBeDisabled();
    await user.click(screen.getByTestId("festival-months-reset"));
    const auto = screen.getByTestId("festival-months-auto");
    expect(auto).toHaveTextContent("Auto – Bakrid calendar");
    // The list is sent for the server to work out, but the chip already
    // names the months it will price, from the same calendar, and Customize
    // can copy them.
    expect(auto).toHaveTextContent(
      "Bakrid months: May 2027, May 2028, Apr 2029, Apr 2030, Apr 2031, Mar 2032, Mar 2033, " +
        "Feb 2034, Feb 2035, Feb 2036",
    );
    expect(screen.getByTestId("festival-months-customize")).toBeInTheDocument();
    expect(runButton()).toBeEnabled();
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("works the months out from confirmed dates, and clearing them restores the calendar", async () => {
    // A document saved with a confirmed date: the server stored the month it
    // worked out from it (May 2027 = month 10 from 2026-08), no anchor.
    const dated = {
      ...DEFAULTS,
      sales: {
        festival_sale_months: [10],
        festival_months_anchor: null,
        festival_date_overrides: ["2027-05-17"],
        festival_date_source: "Hyderabad committee",
      },
    };
    const { run } = await renderLoaded(dated);
    expect(screen.getByTestId("festival-months-dates")).toHaveTextContent(
      "Worked out from the confirmed festival dates below.",
    );
    expect(screen.queryByLabelText(/Festival Sale Months/)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Confirmed festival dates (optional)"), {
      target: { value: "" },
    });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales?.festival_date_overrides).toBeNull();
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("keeps the user's own list on its calendar months while dates stand in for it", async () => {
    // Dates typed over the user's own [10, 22] (May 2027, May 2028 from
    // 2026-08); the start month moves; clearing the dates brings back the
    // same two Bakrids, counted from the new start.
    const { run } = await renderLoaded(ownList([10, 22]));
    const dates = screen.getByLabelText("Confirmed festival dates (optional)");
    fireEvent.change(dates, { target: { value: "2027-05-17" } });
    fireEvent.change(startMonth(), { target: { value: "2026-11" } });
    fireEvent.change(dates, { target: { value: "" } });
    expect(festivalList()).toHaveValue("7, 19");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([7, 19]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("restores the calendar when dates saved with a document are cleared after a start move", async () => {
    const dated = {
      ...DEFAULTS,
      sales: {
        festival_sale_months: [10],
        festival_months_anchor: null,
        festival_date_overrides: ["2027-05-17"],
        festival_date_source: null,
      },
    };
    const { run } = await renderLoaded(dated);
    fireEvent.change(startMonth(), { target: { value: "2026-11" } });
    fireEvent.change(screen.getByLabelText("Confirmed festival dates (optional)"), {
      target: { value: "" },
    });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("keeps the calendar's list when dates typed over it are cleared again", async () => {
    const { run } = await renderLoaded();
    const dates = screen.getByLabelText("Confirmed festival dates (optional)");
    fireEvent.change(dates, { target: { value: "2027-05-27" } });
    expect(screen.getByTestId("festival-months-dates")).toBeInTheDocument();
    fireEvent.change(dates, { target: { value: "" } });
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual(PRESET_MONTHS);
    expect(body.assumptions.sales?.festival_months_anchor).toBe("2026-08");
  });
});

describe("SimulationPage Bakrid festival months: start-month round trips", () => {
  // The user's own list is always re-counted from the list as it stood before
  // the first move, so no sequence of moves can lose a month for good, and a
  // move that leaves none of the months inside the plan (the list is [] in
  // between) never turns into the explicit "no festival months".
  const moveStart = (value: string) => fireEvent.change(startMonth(), { target: { value } });

  it("leaves the user's own list as it was after an exact round trip", async () => {
    // [10] from 2026-08 is May 2027, which a 2027-06 start leaves out.
    const { run } = await renderLoaded(ownList([10]));
    moveStart("2027-06");
    expect(festivalList()).toHaveValue("");
    expect(screen.queryByTestId("festival-months-calendar")).not.toBeInTheDocument();
    moveStart("2026-08");
    expect(festivalList()).toHaveValue("10");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([10]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("brings back every month a move dropped, through a year-first edit and back", async () => {
    // [10, 22] from 2026-08: May 2027 and May 2028. Typing the year first
    // passes through 2028-08, before both of them.
    const { run } = await renderLoaded(ownList([10, 22]));
    moveStart("2028-08");
    expect(festivalList()).toHaveValue("");
    moveStart("2028-05");
    // May 2028 is month 1 of a 2028-05 plan.
    expect(festivalList()).toHaveValue("1");
    expect(screen.getByTestId("festival-months-calendar")).toHaveTextContent(
      "Calendar months: May 2028",
    );
    moveStart("2026-08");
    expect(festivalList()).toHaveValue("10, 22");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([10, 22]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("keeps an explicit empty list empty wherever the start moves", async () => {
    const { run } = await renderLoaded(ownList([]));
    moveStart("2026-11");
    moveStart("2026-03");
    expect(festivalList()).toHaveValue("");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("forgets the months a move dropped once a saved scenario is loaded", async () => {
    // The scenario's own explicit "no festival months" at 2027-06 is the very
    // list the editor holds after moving [10] (May 2027) to 2027-06; after the
    // load it is that scenario's list, and moving back must not bring May 2027
    // in from the document the load replaced.
    const plain = scenarioRow(1, "No festival", ownList([], "2027-06"));
    const { user, run } = await renderLoaded(ownList([10]), [plain]);
    moveStart("2027-06");
    expect(festivalList()).toHaveValue("");
    const row = screen.getByText("No festival").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Load" }));
    expect(screen.getByText("Editing scenario: No festival")).toBeInTheDocument();
    moveStart("2026-08");
    expect(festivalList()).toHaveValue("");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("restores the calendar when saved dates are cleared after a start round trip", async () => {
    // Saved with a confirmed date: the server stored May 2027 as month 10 of
    // 2026-08. A 2027-06 start leaves it out; moving back must bring it back,
    // so clearing the dates still recognises the dates' own list.
    const dated = {
      ...DEFAULTS,
      sales: {
        festival_sale_months: [10],
        festival_months_anchor: null,
        festival_date_overrides: ["2027-05-17"],
        festival_date_source: null,
      },
    };
    const { run } = await renderLoaded(dated);
    moveStart("2027-06");
    moveStart("2026-08");
    fireEvent.change(screen.getByLabelText("Confirmed festival dates (optional)"), {
      target: { value: "" },
    });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales?.festival_date_overrides).toBeNull();
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("restores the calendar when saved dates are cleared after a move past their months", async () => {
    // A two-year plan from 2026-08 saved with three Bakrid dates: the server
    // kept May 2027 and May 2028 ([10, 22]); Apr 2029 (month 33) was past the
    // horizon. From 2028-06 both kept months fall before the plan (the list
    // is []) while Apr 2029 (month 11) is inside it: the moved list and the
    // dates' months at the new start disagree, yet the list is still the
    // dates' own, and clearing the dates must hand over to the calendar, not
    // leave "no festival months".
    const dated = {
      ...DEFAULTS,
      meta: { horizon_months: 24, start_year_month: "2026-08" },
      sales: {
        festival_sale_months: [10, 22],
        festival_months_anchor: null,
        festival_date_overrides: ["2027-05-17", "2028-05-05", "2029-04-24"],
        festival_date_source: null,
      },
    };
    const { run } = await renderLoaded(dated);
    moveStart("2028-06");
    fireEvent.change(screen.getByLabelText("Confirmed festival dates (optional)"), {
      target: { value: "" },
    });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.meta?.horizon_months).toBe(24);
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });
});

describe("SimulationPage Bakrid festival months: clearing confirmed dates", () => {
  // A scenario saved with two confirmed Bakrid dates from a 2026-08 start: the
  // server stored the months it worked out from them, May 2027 (10) and May
  // 2028 (22), with a null anchor. That list stands only for the dates, so
  // whatever is edited before the dates are cleared, clearing them hands the
  // months to the calendar. Dates typed in the session bring back the list
  // they stood in for instead.
  const DATED = {
    ...DEFAULTS,
    sales: {
      festival_sale_months: [10, 22],
      festival_months_anchor: null,
      festival_date_overrides: ["2027-05-17", "2028-05-05"],
      festival_date_source: null,
    },
  };
  const datesField = () => screen.getByLabelText("Confirmed festival dates (optional)");
  const moveStart = (value: string) => fireEvent.change(startMonth(), { target: { value } });

  async function load(user: ReturnType<typeof userEvent.setup>, name: string) {
    const row = screen.getByText(name).closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Load" }));
    expect(screen.getByText(`Editing scenario: ${name}`)).toBeInTheDocument();
  }

  it("hands the months to the calendar after the edited dates were saved", async () => {
    const saved = scenarioRow(1, "Dated", DATED);
    const patches: RunBody[] = [];
    const { user, run } = await renderLoaded(DEFAULTS, [saved]);
    server.use(
      http.patch("/api/simulation/scenarios/1", async ({ request }) => {
        const body = (await request.json()) as RunBody & { expected_revision: number };
        patches.push(body);
        return HttpResponse.json({
          ...saved,
          assumptions: body.assumptions,
          revision: body.expected_revision + 1,
        });
      }),
    );
    await load(user, "Dated");
    fireEvent.change(datesField(), { target: { value: "2027-05-17" } });
    await user.click(screen.getByRole("button", { name: "Update Dated" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0].assumptions.sales?.festival_date_overrides).toEqual(["2027-05-17"]);
    // The editor still holds the list loaded with the two dates.
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales?.festival_date_overrides).toBeNull();
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("hands the calendar back, not 'no festival months', when the saved dates fell past a horizon since raised", async () => {
    // A one-year plan saved with the May 2028 date (month 22): past its 12
    // months, so the server stored []. Comparing that [] with the dates'
    // months at 10 years ([22]) took it for the user's own "no festival
    // months", switching the Bakrid price off for the whole plan.
    const pastHorizon = {
      ...DATED,
      meta: { horizon_months: 12, start_year_month: "2026-08" },
      sales: { ...DATED.sales, festival_sale_months: [], festival_date_overrides: ["2028-05-05"] },
    };
    const { user, run } = await renderLoaded(pastHorizon);
    await user.click(screen.getByRole("button", { name: "10 yr" }));
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(screen.getByTestId("festival-months-auto")).toHaveTextContent(
      "Bakrid months: May 2027, May 2028, Apr 2029",
    );
    const body = await run();
    expect(body.assumptions.meta?.horizon_months).toBe(120);
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("still hands the months to the calendar after 'Use current herd' and a start move", async () => {
    server.use(
      http.get("/api/simulation/herd-snapshot", () =>
        HttpResponse.json({
          does: 48,
          bucks: 3,
          f_kids: 4,
          f_weaners: 5,
          f_growers: 6,
          m_kids: 3,
          m_weaners: 2,
          m_growers: 1,
          total_head: 72,
        }),
      ),
    );
    const { user, run } = await renderLoaded(DATED);
    fireEvent.change(datesField(), { target: { value: "2028-05-05" } });
    toastMocks.success.mockClear();
    await user.click(screen.getByRole("button", { name: "Use current herd" }));
    await waitFor(() =>
      expect(toastMocks.success).toHaveBeenCalledWith("Loaded current herd (72 head)."),
    );
    moveStart("2026-11");
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toBeNull();
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("brings back the user's own list after dates typed over it were edited and cleared", async () => {
    // [3, 15] from 2026-08: the owner's own October 2026 and October 2027.
    const { run } = await renderLoaded(ownList([3, 15]));
    fireEvent.change(datesField(), { target: { value: "2027-05-17, 2028-05-05" } });
    fireEvent.change(datesField(), { target: { value: "2028-05-05" } });
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(festivalList()).toHaveValue("3, 15");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([3, 15]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("judges each loaded scenario by the dates it was saved with", async () => {
    const dated = scenarioRow(1, "Dated", DATED);
    const own = scenarioRow(2, "Own October", ownList([3, 15]));
    const { user, run } = await renderLoaded(DEFAULTS, [dated, own]);

    // A document with dates, then one without: dates typed over the second
    // document's own list bring that list back.
    await load(user, "Dated");
    await load(user, "Own October");
    fireEvent.change(datesField(), { target: { value: "2027-05-17" } });
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(festivalList()).toHaveValue("3, 15");
    const own1 = await run();
    expect(own1.assumptions.sales?.festival_sale_months).toEqual([3, 15]);
    expect(own1.assumptions.sales?.festival_months_anchor).toBeNull();

    // And the other way round: the dated document's list goes to the calendar.
    await load(user, "Dated");
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const auto = await run();
    expect(auto.assumptions.sales?.festival_sale_months).toBeNull();
    expect(auto.assumptions.sales?.festival_months_anchor).toBeNull();
  });
});

describe("SimulationPage Bakrid festival months: the calendar the run prices", () => {
  const moveStart = (value: string) => fireEvent.change(startMonth(), { target: { value } });

  it("names the Bakrids a later start reaches, and offers Customize only from a real start month", async () => {
    // The defaults' list was worked out for 2026-08 and ends at Feb 2036. From
    // 2027-06 the 10-year window runs to May 2037 and holds Jan 2037 too.
    const { user, run } = await renderLoaded();
    moveStart("2027-0");
    const auto = screen.getByTestId("festival-months-auto");
    expect(auto).toHaveTextContent("Auto – Bakrid calendar");
    expect(auto).not.toHaveTextContent("Bakrid months:");
    expect(screen.queryByTestId("festival-months-customize")).not.toBeInTheDocument();

    moveStart("2027-06");
    expect(screen.getByTestId("festival-months-auto")).toHaveTextContent(
      "Bakrid months: May 2028, Apr 2029, Apr 2030, Apr 2031, Mar 2032, Mar 2033, Feb 2034, " +
        "Feb 2035, Feb 2036, Jan 2037",
    );
    await user.click(screen.getByTestId("festival-months-customize"));
    expect(festivalList()).toHaveValue("12, 23, 35, 47, 58, 70, 81, 93, 105, 116");
    expect(screen.getByTestId("festival-months-calendar")).toHaveTextContent("Jan 2037");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([
      12, 23, 35, 47, 58, 70, 81, 93, 105, 116,
    ]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });
});
