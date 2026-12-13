/**
 * Independent tests for planning-01 on the Simulation editor
 * (fe-simulation-planner-1, fe-simulation-planner-5).
 *
 * sales.festival_sale_months counts months from meta.start_year_month. The
 * user's own list (festival_months_anchor null) must stay on the same calendar
 * months when the start month moves, and a month that a later start leaves
 * out must come back when the start moves back (the editor keeps the list as
 * it stood before the first move). The embedded calendar's list (anchor set)
 * is shown read-only; months past the horizon never block Run; confirmed
 * dates stand in for the list. Telugu renders every new string.
 *
 * Month arithmetic used below (month 1 = the start month):
 * - from 2026-11: Jan 2027 = 3, May 2027 = 7, Jan 2028 = 15;
 * - from 2027-01: May 2027 = 5;
 * - from 2027-02: May 2027 = 4, Jan 2028 = 12;
 * - from 2026-08: May 2027 = 10, Mar 2032 = 68, Feb 2036 = 115.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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

function ownList(months: number[], start: string) {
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
type RunBody = {
  assumptions: { meta?: { horizon_months?: number; start_year_month?: string }; sales?: Sales };
};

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

function registerApi(defaults: Record<string, unknown>, scenarios: unknown[] = []) {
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
  return runs;
}

async function renderEnglish(defaults: Record<string, unknown>, scenarios: unknown[] = []) {
  const runs = registerApi(defaults, scenarios);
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
  return { user, run, runButton };
}

const startMonth = () => document.getElementById("sim-meta-start_year_month") as HTMLInputElement;
const festivalList = () =>
  document.getElementById("sim-sales-festival_sale_months") as HTMLInputElement | null;
const moveStart = (value: string) => fireEvent.change(startMonth(), { target: { value } });

describe("SimulationPage planning-01 (independent): the user's own festival months", () => {
  it("brings back the user's only month when the start moves past it and back again", async () => {
    // The owner's own list: May 2027 only (month 7 from 2026-11). Looking at
    // a 2027-11 start leaves May 2027 before the plan; moving back to
    // 2026-11 must restore it, as it restores a month when others remain.
    const { run } = await renderEnglish(ownList([7], "2026-11"));
    expect(festivalList()).toHaveValue("7");
    moveStart("2027-11");
    moveStart("2026-11");
    // What the run prices: an empty list is the explicit "no festival
    // months", which switches the Bakrid price off for the whole plan.
    const body = await run();
    expect(body.assumptions.meta?.start_year_month).toBe("2026-11");
    expect(body.assumptions.sales?.festival_sale_months).toEqual([7]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
    expect(festivalList()).toHaveValue("7");
  });

  it("keeps May 2027 when the year is typed before the month (2026-11 to 2027-01)", async () => {
    // A month field passes through 2027-11 on the way from 2026-11 to
    // 2027-01 when the year is typed first. May 2027 is inside the 2027-01
    // plan (month 5) and must not be lost on the way.
    const { run } = await renderEnglish(ownList([7], "2026-11"));
    moveStart("2027-11");
    moveStart("2027-01");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([5]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
    expect(festivalList()).toHaveValue("5");
  });

  it("brings back a month a later start dropped after the herd is loaded in between", async () => {
    // [10, 22] from 2026-08 are May 2027 and May 2028. A 2027-06 start leaves
    // May 2027 out ([12] = May 2028). "Use current herd" replaces only the
    // herd counts; moving the start back must still restore May 2027.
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
    const { user, run } = await renderEnglish(ownList([10, 22], "2026-08"));
    moveStart("2027-06");
    expect(festivalList()).toHaveValue("12");
    toastMocks.success.mockClear();
    await user.click(screen.getByRole("button", { name: "Use current herd" }));
    await waitFor(() =>
      expect(toastMocks.success).toHaveBeenCalledWith("Loaded current herd (72 head)."),
    );
    moveStart("2026-08");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([10, 22]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("re-counts each loaded scenario's own months from that scenario, not an earlier one", async () => {
    const sankranti = scenarioRow(1, "Sankranti", ownList([3, 15], "2026-11"));
    const bakrid = scenarioRow(2, "May only", ownList([7], "2026-11"));
    const { user, run } = await renderEnglish(DEFAULTS, [sankranti, bakrid]);

    const load = async (name: string) => {
      const row = screen.getByText(name).closest("tr") as HTMLElement;
      await user.click(within(row).getByRole("button", { name: "Load" }));
    };
    await load("Sankranti");
    moveStart("2027-02");
    // Jan 2027 falls before a 2027-02 start; Jan 2028 is month 12.
    expect(festivalList()).toHaveValue("12");

    await load("May only");
    expect(festivalList()).toHaveValue("7");
    moveStart("2027-02");
    expect(festivalList()).toHaveValue("4");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([4]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("keeps Run enabled on '5 yr' with the user's months past 60, and sends them for the server to leave out", async () => {
    // fe-simulation-planner-5 for a list of the user's own: 68 (Mar 2032)
    // and 115 (Feb 2036) are past a 60-month horizon from 2026-08.
    const { user, run, runButton } = await renderEnglish(ownList([10, 68, 115], "2026-08"));
    await user.click(screen.getByRole("button", { name: "5 yr" }));
    expect(screen.queryByText(/Festival sale months must be/)).not.toBeInTheDocument();
    expect(festivalList()).not.toHaveAttribute("aria-invalid");
    expect(screen.getByTestId("festival-months-past-horizon")).toHaveTextContent(
      "Months past the horizon are left out of this run: 68, 115.",
    );
    expect(screen.getByTestId("festival-months-calendar")).toHaveTextContent(
      "Calendar months: May 2027",
    );
    expect(screen.getByTestId("festival-months-calendar")).not.toHaveTextContent("2032");
    expect(runButton()).toBeEnabled();
    const body = await run();
    expect(body.assumptions.meta?.horizon_months).toBe(60);
    expect(body.assumptions.sales?.festival_sale_months).toEqual([10, 68, 115]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("does not let a half-typed list block Run once confirmed dates stand in for it", async () => {
    // fe-simulation-planner-5: the list was checked (and blocked Run) while
    // festival_date_overrides were set, although the server then ignores it.
    const { user, run, runButton } = await renderEnglish(ownList([10, 22], "2026-08"));
    const list = festivalList() as HTMLInputElement;
    await user.clear(list);
    await user.type(list, "10, 10");
    expect(runButton()).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Confirmed festival dates (optional)"), {
      target: { value: "2027-05-17" },
    });
    expect(screen.getByTestId("festival-months-dates")).toBeInTheDocument();
    expect(festivalList()).toBeNull();
    expect(screen.queryByText("Festival sale months must not contain duplicates.")).toBeNull();
    expect(runButton()).toBeEnabled();
    const body = await run();
    expect(body.assumptions.sales?.festival_date_overrides).toEqual(["2027-05-17"]);
  });

  it("never rewrites the embedded calendar's list or anchor in the editor when the start or horizon moves", async () => {
    const { user, run } = await renderEnglish(DEFAULTS);
    moveStart("2027-03");
    await user.click(screen.getByRole("button", { name: "20 yr" }));
    moveStart("2026-11");
    const body = await run();
    expect(body.assumptions.meta?.start_year_month).toBe("2026-11");
    expect(body.assumptions.meta?.horizon_months).toBe(240);
    expect(body.assumptions.sales?.festival_sale_months).toEqual(PRESET_MONTHS);
    expect(body.assumptions.sales?.festival_months_anchor).toBe("2026-08");
    expect(festivalList()).toBeNull();
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
  });
});

describe("SimulationPage planning-01 (independent): Telugu", () => {
  const teMonth = (yearMonth: string) => {
    const [year, month] = yearMonth.split("-").map(Number);
    return new Intl.DateTimeFormat("te-IN", {
      month: "short",
      year: "numeric",
      timeZone: "UTC",
    }).format(new Date(Date.UTC(year, month - 1, 1)));
  };

  async function renderTelugu(defaults: Record<string, unknown>) {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const runs = registerApi(defaults);
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <SimulationPage />
      </LanguageProvider>,
      createTestQueryClient(),
    );
    await waitFor(() => expect(startMonth()).not.toBeNull());
    const sales = Array.from(document.querySelectorAll("summary")).find(
      (summary) => summary.textContent?.trim() === "అమ్మకాలు",
    );
    expect(sales).toBeDefined();
    await user.click(sales as HTMLElement);
    return { user, runs };
  }

  it("names the embedded calendar and its months in Telugu, and offers Customize", async () => {
    const { user } = await renderTelugu(DEFAULTS);
    const auto = screen.getByTestId("festival-months-auto");
    expect(auto).toHaveTextContent("ఆటోమేటిక్ – బక్రీద్ క్యాలెండర్");
    expect(auto).toHaveTextContent(
      `బక్రీద్ నెలలు: ${teMonth("2027-05")}, ${teMonth("2028-05")}, ${teMonth("2029-04")}`,
    );
    expect(auto).not.toHaveTextContent("May");
    expect(screen.getByText(/పొందుపరిచిన క్యాలెండర్ నుంచి మళ్లీ లెక్కిస్తాం/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "సొంత నెలలు పెట్టండి" }));
    expect(festivalList()).toHaveValue("10, 22, 33, 45, 57, 68, 80, 91, 103, 115");
    expect(screen.getByTestId("festival-months-calendar")).toHaveTextContent(
      `క్యాలెండర్ నెలలు: ${teMonth("2027-05")}, ${teMonth("2028-05")}`,
    );
    expect(screen.getByRole("button", { name: "బక్రీద్ క్యాలెండర్‌కు మార్చండి" })).toBeInTheDocument();
  });

  it("explains months past the horizon in Telugu without calling them an error", async () => {
    await renderTelugu(ownList([10, 130], "2026-08"));
    expect(screen.getByTestId("festival-months-past-horizon")).toHaveTextContent(
      "కాల పరిమితి దాటిన ఈ నెలలు ఈ అంచనాలో లెక్కలోకి రావు: 130.",
    );
    expect(festivalList()).not.toHaveAttribute("aria-invalid");
    expect(screen.getByRole("button", { name: "అనుకరణ నడపండి" })).toBeEnabled();
  });

  it("says in Telugu that the months come from the confirmed dates", async () => {
    await renderTelugu({
      ...DEFAULTS,
      sales: {
        festival_sale_months: [10],
        festival_months_anchor: null,
        festival_date_overrides: ["2027-05-17"],
        festival_date_source: null,
      },
    });
    expect(screen.getByTestId("festival-months-dates")).toHaveTextContent(
      "కింద ఇచ్చిన నిర్ధారించిన పండుగ తేదీల నుంచి లెక్కిస్తాం.",
    );
  });
});

/** True when the run sends the festival months as the embedded Bakrid
 * calendar: a list for the server to work out (null) or a list carrying the
 * start month it was worked out for. A non-null list with a null anchor is the
 * user's own list, which the server keeps exactly as written. */
function sentAsCalendar(sales: Sales | undefined): boolean {
  return sales?.festival_sale_months == null || typeof sales.festival_months_anchor === "string";
}

describe("SimulationPage planning-01 (independent, round 2): clearing saved festival dates", () => {
  // A scenario saved with two confirmed Bakrid dates from a 2026-08 start: the
  // server stored the months it worked out from them (May 2027 = 10, May 2028
  // = 22) with a null anchor. The date editor's help promises "leave blank to
  // use the embedded calendar"; before planning-01 the server also re-derived
  // [10, 22] (a prefix of the 2026-08 Bakrid chain) into the full calendar.
  const DATED = {
    ...DEFAULTS,
    sales: {
      ...DEFAULTS.sales,
      festival_sale_months: [10, 22],
      festival_months_anchor: null,
      festival_date_overrides: ["2027-05-17", "2028-05-05"],
      festival_date_source: "Hyderabad moon-sighting committee",
    },
  };
  const datesField = () =>
    screen.getByLabelText("Confirmed festival dates (optional)") as HTMLInputElement;

  async function loadSaved(document: Record<string, unknown>) {
    const session = await renderEnglish(DEFAULTS, [scenarioRow(7, "Confirmed Bakrid", document)]);
    const row = screen.getByText("Confirmed Bakrid").closest("tr") as HTMLElement;
    await session.user.click(within(row).getByRole("button", { name: "Load" }));
    expect(screen.getByText("Editing scenario: Confirmed Bakrid")).toBeInTheDocument();
    expect(screen.getByTestId("festival-months-dates")).toBeInTheDocument();
    return session;
  }

  it("hands the months back to the Bakrid calendar when the dates are backspaced away", async () => {
    // Backspacing "2027-05-17, 2028-05-05" passes through "2027-05-17", a
    // valid one-date list, on its way to empty.
    const { user, run } = await loadSaved(DATED);
    const field = datesField();
    await user.type(field, "{Backspace}".repeat(field.value.length));
    expect(field).toHaveValue("");
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales?.festival_date_overrides).toBeNull();
    expect(body.assumptions.sales).toSatisfy(
      sentAsCalendar,
      "cleared dates must leave the festival months to the embedded Bakrid calendar",
    );
  });

  it("hands the months back to the calendar when one date is removed before the other", async () => {
    const { run } = await loadSaved(DATED);
    fireEvent.change(datesField(), { target: { value: "2028-05-05" } });
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales).toSatisfy(
      sentAsCalendar,
      "cleared dates must leave the festival months to the embedded Bakrid calendar",
    );
  });

  it("hands the months back to the calendar when the horizon grew after the dates were saved", async () => {
    // A one-year plan from 2026-08 (months 1-12): the server kept May 2027 (10)
    // and left May 2028 (22) out. The owner then picks "10 yr" and clears the
    // dates.
    const oneYear = {
      ...DATED,
      meta: { horizon_months: 12, start_year_month: "2026-08" },
      sales: { ...DATED.sales, festival_sale_months: [10] },
    };
    const { user, run } = await loadSaved(oneYear);
    await user.click(screen.getByRole("button", { name: "10 yr" }));
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.meta?.horizon_months).toBe(120);
    expect(body.assumptions.sales).toSatisfy(
      sentAsCalendar,
      "cleared dates must leave the festival months to the embedded Bakrid calendar",
    );
  });
});

describe("SimulationPage planning-01 (independent, round 2): Customize copies the calendar the run prices", () => {
  // India Bakrid (Eid al-Adha) months, typed from the published and projected
  // dates: 17 May 2027, 5 May 2028, 24 Apr 2029, 14 Apr 2030, 3 Apr 2031,
  // 22 Mar 2032, 11 Mar 2033, 28 Feb 2034, 17 Feb 2035, 6 Feb 2036,
  // 26 Jan 2037, 15 Jan 2038, 5 Jan 2039, 26 Dec 2039, 15 Dec 2040,
  // 4 Dec 2041, 23 Nov 2042, 12 Nov 2043, 1 Nov 2044, 21 Oct 2045.
  const BAKRID = [
    "2027-05", "2028-05", "2029-04", "2030-04", "2031-04", "2032-03", "2033-03",
    "2034-02", "2035-02", "2036-02", "2037-01", "2038-01", "2039-01", "2039-12",
    "2040-12", "2041-12", "2042-11", "2043-11", "2044-11", "2045-10",
  ];
  const monthOf = (start: string, yearMonth: string) =>
    (Number(yearMonth.slice(0, 4)) - Number(start.slice(0, 4))) * 12 +
    Number(yearMonth.slice(5, 7)) -
    Number(start.slice(5, 7)) +
    1;
  const bakridMonths = (start: string, horizon: number) =>
    BAKRID.map((yearMonth) => monthOf(start, yearMonth)).filter(
      (month) => month >= 1 && month <= horizon,
    );

  /** The festival fields as the server echoes them in executed_assumptions:
   * the user's own list (null anchor) pruned to the horizon, anything else
   * worked out from the Bakrid calendar for the run's own start and horizon. */
  function echoed(body: RunBody) {
    const start = body.assumptions.meta?.start_year_month ?? "2026-08";
    const horizon = body.assumptions.meta?.horizon_months ?? 120;
    const sales = body.assumptions.sales ?? {};
    if (sales.festival_months_anchor === null && Array.isArray(sales.festival_sale_months))
      return {
        ...body.assumptions,
        sales: {
          ...sales,
          festival_sale_months: sales.festival_sale_months.filter((month) => month <= horizon),
        },
      };
    const derived = bakridMonths(start, horizon);
    return {
      ...body.assumptions,
      sales: {
        ...sales,
        festival_sale_months: derived.length > 0 ? derived : null,
        festival_months_anchor: derived.length > 0 ? start : null,
      },
    };
  }

  /** The editor against a run endpoint that echoes executed_assumptions the
   * way the server does. */
  async function renderEchoing(defaults: Record<string, unknown>) {
    const runs: RunBody[] = [];
    server.use(
      permissionsHandler(["simulation.view", "simulation.manage"]),
      http.get("/api/simulation/defaults/breeds", () =>
        HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
      ),
      http.get("/api/simulation/defaults", () => HttpResponse.json(defaults)),
      http.get("/api/simulation/scenarios", () =>
        HttpResponse.json({ items: [], total: 0, limit: 20, offset: 0 }),
      ),
      http.post("/api/simulation/run", async ({ request }) => {
        const body = (await request.json()) as RunBody;
        runs.push(body);
        return HttpResponse.json({ ...RESULT, executed_assumptions: echoed(body) });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<SimulationPage />, createTestQueryClient());
    expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
    await user.click(screen.getByText("Sales"));
    async function run(): Promise<RunBody> {
      const before = runs.length;
      await user.click(screen.getByRole("button", { name: "Run simulation" }));
      await waitFor(() => expect(runs).toHaveLength(before + 1));
      return runs[runs.length - 1];
    }
    return { user, run };
  }

  it("names every Bakrid month a 20-year run prices on the calendar chip", async () => {
    // The run sends the anchored list and the server works it out for 240
    // months: May 2027 ... Oct 2045, 20 Bakrids. The chip says which months
    // carry the Bakrid price; it must not stop at the preset's Feb 2036.
    const { user, run } = await renderEchoing(DEFAULTS);
    await user.click(screen.getByRole("button", { name: "20 yr" }));
    const auto = await run();
    expect(auto.assumptions.meta?.horizon_months).toBe(240);
    expect(auto.assumptions.sales?.festival_months_anchor).toBe("2026-08");
    expect(bakridMonths("2026-08", 240)).toHaveLength(20);
    const chip = screen.getByTestId("festival-months-auto");
    for (const label of ["Jan 2037", "Dec 2039", "Nov 2044", "Oct 2045"])
      expect(chip).toHaveTextContent(label);
  });

  it("copies every Bakrid month of a 20-year plan on Customize, not only the preset's first ten", async () => {
    // Customize turns the calendar the run prices into the owner's own list:
    // with no edit, the next run must price the same 20 Bakrid months.
    const { user, run } = await renderEchoing(DEFAULTS);
    await user.click(screen.getByRole("button", { name: "20 yr" }));
    await user.click(screen.getByTestId("festival-months-customize"));
    const expected = bakridMonths("2026-08", 240);
    expect(festivalList()).toHaveValue(expected.join(", "));
    const own = await run();
    expect(own.assumptions.sales?.festival_sale_months).toEqual(expected);
    expect(own.assumptions.sales?.festival_months_anchor).toBeNull();
  });

  it("copies the January 2037 Bakrid that a plan started a year later reaches", async () => {
    // From 2027-06 the 10-year window (to May 2037) holds May 2028 (12) ...
    // Feb 2036 (105) and Jan 2037 (116); May 2027 falls before it.
    const { user, run } = await renderEchoing(DEFAULTS);
    moveStart("2027-06");
    const expected = bakridMonths("2027-06", 120);
    expect(expected).toEqual([12, 23, 35, 47, 58, 70, 81, 93, 105, 116]);
    await user.click(screen.getByTestId("festival-months-customize"));
    const own = await run();
    expect(own.assumptions.sales?.festival_sale_months).toEqual(expected);
  });
});

describe("SimulationPage planning-01 (independent, round 3): a conflict refresh replaces the festival state", () => {
  // Another operator saved the scenario while this editor held it. The
  // Update answers 409 and the editor reloads the latest revision. What the
  // festival months stand for must then come from that revision, not from
  // this editor's session: from 2026-11, May 2027 is month 7, Jan 2027 month
  // 3, Jan 2028 month 15.
  const CONFLICT =
    "This scenario changed elsewhere. The editor was refreshed to the latest revision; review it before saving again.";
  const datesField = () =>
    screen.getByLabelText("Confirmed festival dates (optional)") as HTMLInputElement;

  async function loadThenConflict(stored: Record<string, unknown>, fresh: Record<string, unknown>) {
    const row = { ...scenarioRow(8, "Shared plan", stored), revision: 3 };
    const latest = { ...scenarioRow(8, "Shared plan", fresh), revision: 4 };
    const session = await renderEnglish(DEFAULTS, [row]);
    server.use(
      http.patch("/api/simulation/scenarios/8", () =>
        HttpResponse.json(
          { detail: "This scenario changed since you opened it; refresh before saving." },
          { status: 409 },
        ),
      ),
      http.get("/api/simulation/scenarios/8", () => HttpResponse.json(latest)),
    );
    const tableRow = screen.getByText("Shared plan").closest("tr") as HTMLElement;
    await session.user.click(within(tableRow).getByRole("button", { name: "Load" }));
    expect(screen.getByText("Editing scenario: Shared plan")).toBeInTheDocument();
    return session;
  }

  async function update(user: ReturnType<typeof userEvent.setup>) {
    toastMocks.error.mockClear();
    await user.click(screen.getByRole("button", { name: "Update Shared plan" }));
    await waitFor(() => expect(toastMocks.error).toHaveBeenCalledWith(CONFLICT));
  }

  it("hands the months to the calendar when dates the other operator saved are cleared", async () => {
    // This editor loaded the owner's own May 2027; the other operator then
    // confirmed the 17 May 2027 date, and the server stored the dates' month.
    const { user, run } = await loadThenConflict(ownList([7], "2026-11"), {
      ...ownList([7], "2026-11"),
      sales: {
        festival_sale_months: [7],
        festival_months_anchor: null,
        festival_date_overrides: ["2027-05-17"],
        festival_date_source: "Hyderabad moon-sighting committee",
      },
    });
    expect(festivalList()).toHaveValue("7");
    await update(user);
    expect(screen.getByTestId("festival-months-dates")).toBeInTheDocument();
    expect(datesField()).toHaveValue("2027-05-17");
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(screen.getByTestId("festival-months-auto")).toBeInTheDocument();
    const body = await run();
    expect(body.assumptions.sales?.festival_date_overrides).toBeNull();
    expect(body.assumptions.sales).toSatisfy(
      sentAsCalendar,
      "dates the latest revision was saved with stand only for themselves",
    );
  });

  it("brings back the latest revision's own months, not this session's, when typed dates are cleared", async () => {
    // This editor loaded Sankranti (Jan 2027, Jan 2028) and typed a date
    // before pressing Update; the other operator had saved May 2027 only.
    const { user, run } = await loadThenConflict(
      ownList([3, 15], "2026-11"),
      ownList([7], "2026-11"),
    );
    fireEvent.change(datesField(), { target: { value: "2027-05-17" } });
    await update(user);
    expect(datesField()).toHaveValue("");
    expect(festivalList()).toHaveValue("7");
    fireEvent.change(datesField(), { target: { value: "2028-05-05" } });
    fireEvent.change(datesField(), { target: { value: "" } });
    expect(festivalList()).toHaveValue("7");
    moveStart("2027-02");
    // May 2027 from 2027-02 is month 4.
    expect(festivalList()).toHaveValue("4");
    const body = await run();
    expect(body.assumptions.sales?.festival_sale_months).toEqual([4]);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
    expect(body.assumptions.sales?.festival_date_overrides).toBeNull();
  });
});

describe("SimulationPage planning-01 (independent, round 4): Calibrate from farm", () => {
  // "Calibrate from farm" today (13 Dec 2026): the server starts the
  // calibrated document in the farm's month and works the Bakrid months out
  // for it, with the anchor naming 2026-12. From 2026-12: May 2027 = 6, May
  // 2028 = 18, Apr 2029 = 29, Apr 2030 = 41, Apr 2031 = 53, Mar 2032 = 64,
  // Mar 2033 = 76, Feb 2034 = 87, Feb 2035 = 99, Feb 2036 = 111 (Jan 2037 is
  // month 122, past the 120-month horizon). From 2027-02 the same Bakrids
  // are 4, 16, 27, 39, 51, 62, 74, 85, 97, 109, and Jan 2037 is month 120.
  const FARM_MONTHS = [6, 18, 29, 41, 53, 64, 76, 87, 99, 111];
  const CALIBRATED = {
    ...DEFAULTS,
    meta: { horizon_months: 120, start_year_month: "2026-12" },
    herd: { does: 61, bucks: 3 },
    sales: { ...DEFAULTS.sales, festival_sale_months: FARM_MONTHS, festival_months_anchor: "2026-12" },
  };
  const CALIBRATION_PERMS = [
    "simulation.view",
    "simulation.manage",
    "animals.view",
    "breeding.view",
    "kidding.view",
    "feeding.view",
    "finance.view",
  ];

  async function renderAndCalibrate() {
    const runs = registerApi(DEFAULTS);
    server.use(
      permissionsHandler(CALIBRATION_PERMS),
      http.get("/api/simulation/calibration", () =>
        HttpResponse.json({
          assumptions: CALIBRATED,
          evidence: [],
          warnings: [],
          coverage_score: 0.4,
          reference_date: "2026-12-13",
          lookback_months: 24,
        }),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(<SimulationPage />, createTestQueryClient());
    expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Calibrate from farm" }));
    await waitFor(() => expect(startMonth()).toHaveValue("2026-12"));
    await user.click(screen.getByText("Sales"));
    async function run(): Promise<RunBody> {
      const before = runs.length;
      await user.click(screen.getByRole("button", { name: "Run simulation" }));
      await waitFor(() => expect(runs).toHaveLength(before + 1));
      return runs[runs.length - 1];
    }
    return { user, run };
  }

  it("shows and runs the farm-records calendar of the farm's month, and leaves a start move to the server", async () => {
    const { user, run } = await renderAndCalibrate();
    expect(screen.getByTestId("festival-months-auto")).toHaveTextContent(
      "Bakrid months: May 2027, May 2028, Apr 2029, Apr 2030, Apr 2031, Mar 2032, Mar 2033, " +
        "Feb 2034, Feb 2035, Feb 2036",
    );
    expect(screen.getByTestId("festival-months-auto")).not.toHaveTextContent("Jan 2037");
    const calibrated = await run();
    expect(calibrated.assumptions.meta?.start_year_month).toBe("2026-12");
    expect(calibrated.assumptions.sales?.festival_sale_months).toEqual(FARM_MONTHS);
    expect(calibrated.assumptions.sales?.festival_months_anchor).toBe("2026-12");

    // One ordinary edit: the plan starts in February instead. The list the
    // editor holds still names its own anchor, so the server works the
    // calendar out again for 2027-02; the chip already names the months the
    // run prices, Jan 2037 included.
    moveStart("2027-02");
    expect(screen.getByTestId("festival-months-auto")).toHaveTextContent(
      "Bakrid months: May 2027, May 2028, Apr 2029, Apr 2030, Apr 2031, Mar 2032, Mar 2033, " +
        "Feb 2034, Feb 2035, Feb 2036, Jan 2037",
    );
    const moved = await run();
    expect(moved.assumptions.meta?.start_year_month).toBe("2027-02");
    expect(moved.assumptions.sales?.festival_sale_months).toEqual(FARM_MONTHS);
    expect(moved.assumptions.sales?.festival_months_anchor).toBe("2026-12");

    await user.click(screen.getByTestId("festival-months-customize"));
    expect(festivalList()).toHaveValue("4, 16, 27, 39, 51, 62, 74, 85, 97, 109, 120");
    const own = await run();
    expect(own.assumptions.sales?.festival_sale_months).toEqual([
      4, 16, 27, 39, 51, 62, 74, 85, 97, 109, 120,
    ]);
    expect(own.assumptions.sales?.festival_months_anchor).toBeNull();
  });
});
