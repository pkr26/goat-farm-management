/**
 * Independent tests for planning-01 on the Planner (be-simulation-api-1,
 * fe-simulation-planner-1, x-time-money-units-1).
 *
 * The clock is pinned to 12 Dec 2026 (IST), so the Planner's start month is
 * 2026-12. The page sends the breed defaults (Bakrid list for the preset's
 * 2026-08 start, anchor 2026-08) with the start moved: the server works the
 * calendar out again for the plan's start. A saved plan's own festival months
 * (anchor null) count from its document's start month, so Plan and Update
 * must re-count them from the start month on the form, there and back. The
 * report's festival_year_months line renders in English and Telugu.
 *
 * Month arithmetic (month 1 = the start month): Jan 2027 is month 3 from
 * 2026-11 and month 5 from 2026-09; Jan 2028 is month 15 and month 17.
 */

import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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

const TODAY = "2026-12-12";
const PRESET_MONTHS = [10, 22, 33, 45, 57, 68, 80, 91, 103, 115];
const DEFAULTS = {
  meta: { horizon_months: 120, start_year_month: "2026-08" },
  herd: { does: 50, bucks: 2 },
  sales: {
    meat_price_per_kg: 370,
    festival_sale_months: PRESET_MONTHS,
    festival_months_anchor: "2026-08",
    festival_date_overrides: null,
    festival_date_source: null,
  },
};

function report(festivalYearMonths: string[]) {
  const evaluation = {
    targets: [
      {
        month: 6,
        animal_class: "male_grower",
        requested: 20,
        filled: 20,
        shortfall: 0,
        price_per_head: 10924,
        revenue: 218480,
        met: true,
      },
    ],
    npv: -851820,
    minimum_cash_balance: -1583597,
    minimum_cash_month: 30,
    additional_working_capital_required: 1583597,
    total_shortfall: 0,
    all_met: true,
  };
  return {
    start_year_month: "2026-12",
    horizon_months: 120,
    targets_echo: [{ year_month: "2027-05", animal_class: "male_grower", count: 20 }],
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
    festival_year_months: festivalYearMonths,
  };
}

function savedPlan(id: number, name: string, start: string, sales: Record<string, unknown>) {
  return {
    id,
    farm_id: 1,
    name,
    notes: "",
    start_year_month: start,
    targets: [{ year_month: "2028-05", animal_class: "male_grower", count: 20 }],
    assumptions: {
      ...DEFAULTS,
      meta: { ...DEFAULTS.meta, start_year_month: start },
      sales: { ...DEFAULTS.sales, ...sales },
    },
    valid: true,
    validation_error: null,
    revision: 3,
    created_at: "2026-11-02T10:00:00Z",
    updated_at: "2026-11-02T10:00:00Z",
  };
}

type Sales = { festival_sale_months?: number[] | null; festival_months_anchor?: string | null };
type Document = { meta?: { start_year_month?: string }; sales?: Sales };
type PlanBody = { assumptions: Document };
type PatchBody = { start_year_month?: string; assumptions?: Document };

function registerApi(plans: unknown[] = []) {
  const runs: PlanBody[] = [];
  const patches: PatchBody[] = [];
  server.use(
    http.get("/api/auth/farms", () => HttpResponse.json(TEST_FARMS)),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed", "semi_intensive"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(DEFAULTS)),
    http.get("/api/planner/plans", () =>
      HttpResponse.json({ items: plans, total: plans.length, limit: 50, offset: 0 }),
    ),
    http.post("/api/planner/plan", async ({ request }) => {
      runs.push((await request.json()) as PlanBody);
      return HttpResponse.json(report(["2027-05", "2028-05", "2029-04"]));
    }),
    http.patch("/api/planner/plans/:id", async ({ request }) => {
      const body = (await request.json()) as PatchBody;
      patches.push(body);
      const plan = plans[0] as Record<string, unknown>;
      return HttpResponse.json({
        ...plan,
        start_year_month: body.start_year_month,
        assumptions: body.assumptions,
        revision: 4,
      });
    }),
  );
  return { runs, patches };
}

const startInput = () => document.getElementById("planner-start") as HTMLInputElement;

describe("PlannerPage planning-01 (independent)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`)); // 11:30 IST
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("plans from the farm's month with the preset's calendar and anchor, for the server to re-derive", async () => {
    const { runs } = registerApi();
    const user = userEvent.setup();
    renderWithProviders(<PlannerPage />, createTestQueryClient());
    expect(await screen.findByText("Sale targets")).toBeInTheDocument();
    expect(startInput()).toHaveValue("2026-12");
    await user.click(screen.getByRole("button", { name: "Add target" }));
    await user.click(screen.getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    const sent = runs[0].assumptions;
    expect(sent.meta?.start_year_month).toBe("2026-12");
    expect(sent.sales?.festival_sale_months).toEqual(PRESET_MONTHS);
    expect(sent.sales?.festival_months_anchor).toBe("2026-08");
    expect(await screen.findByTestId("planner-festival-months")).toHaveTextContent(
      "Bakrid months used in this plan: May 2027, May 2028, Apr 2029",
    );
  });

  it("re-counts a saved plan's own months from the form's start month, there and back, for Plan and Update", async () => {
    // The owner's own months: Jan 2027 and Jan 2028 from a 2026-11 plan.
    const own = savedPlan(7, "Sankranti", "2026-11", {
      festival_sale_months: [3, 15],
      festival_months_anchor: null,
    });
    const { runs, patches } = registerApi([own]);
    const user = userEvent.setup();
    renderWithProviders(<PlannerPage />, createTestQueryClient());
    await user.click((await screen.findAllByRole("button", { name: "Open" }))[0]!);
    expect(startInput()).toHaveValue("2026-11");

    fireEvent.change(startInput(), { target: { value: "2026-09" } });
    await user.click(screen.getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0].assumptions.meta?.start_year_month).toBe("2026-09");
    expect(runs[0].assumptions.sales?.festival_sale_months).toEqual([5, 17]);
    expect(runs[0].assumptions.sales?.festival_months_anchor).toBeNull();

    await user.click(screen.getByRole("button", { name: "Update “Sankranti”" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0].start_year_month).toBe("2026-09");
    expect(patches[0].assumptions?.meta?.start_year_month).toBe("2026-09");
    expect(patches[0].assumptions?.sales?.festival_sale_months).toEqual([5, 17]);
    expect(patches[0].assumptions?.sales?.festival_months_anchor).toBeNull();

    fireEvent.change(startInput(), { target: { value: "2026-11" } });
    await user.click(screen.getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(runs).toHaveLength(2));
    expect(runs[1].assumptions.meta?.start_year_month).toBe("2026-11");
    expect(runs[1].assumptions.sales?.festival_sale_months).toEqual([3, 15]);
  });

  it("sends a saved plan's embedded calendar unchanged when its start moves", async () => {
    // A plan saved after planning-01: the server stored the 2026-11 Bakrid
    // months (May 2027 = 7, ...) with the anchor naming 2026-11.
    const auto = savedPlan(8, "Bakrid", "2026-11", {
      festival_sale_months: [7, 19, 30, 42, 54, 65, 77, 88, 100, 112],
      festival_months_anchor: "2026-11",
    });
    const { runs } = registerApi([auto]);
    const user = userEvent.setup();
    renderWithProviders(<PlannerPage />, createTestQueryClient());
    await user.click((await screen.findAllByRole("button", { name: "Open" }))[0]!);
    fireEvent.change(startInput(), { target: { value: "2026-10" } });
    await user.click(screen.getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    const sent = runs[0].assumptions;
    expect(sent.meta?.start_year_month).toBe("2026-10");
    expect(sent.sales?.festival_sale_months).toEqual([7, 19, 30, 42, 54, 65, 77, 88, 100, 112]);
    expect(sent.sales?.festival_months_anchor).toBe("2026-11");
  });

  it("names the Bakrid months of the plan in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const { runs } = registerApi();
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PlannerPage />
      </LanguageProvider>,
      createTestQueryClient(),
    );
    await waitFor(() => expect(startInput()).not.toBeNull());
    await user.click(await screen.findByRole("button", { name: "లక్ష్యం చేర్చండి" }));
    await user.click(screen.getByRole("button", { name: "ప్లాన్ చేయండి" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    const te = (year: number, month: number) =>
      new Intl.DateTimeFormat("te-IN", { month: "short", year: "numeric", timeZone: "UTC" }).format(
        new Date(Date.UTC(year, month - 1, 1)),
      );
    const note = await screen.findByTestId("planner-festival-months");
    expect(note).toHaveTextContent(
      `ఈ ప్లాన్‌లో లెక్కించిన బక్రీద్ నెలలు: ${te(2027, 5)}, ${te(2028, 5)}, ${te(2029, 4)}`,
    );
    expect(note).not.toHaveTextContent("Bakrid");
  });
});

describe("PlannerPage planning-01 (independent, round 4): farm records", () => {
  // "Use farm records" today (12 Dec 2026): the server starts the calibrated
  // document in the farm's month and works the Bakrid months out for it, with
  // the anchor naming 2026-12 (May 2027 = 6, May 2028 = 18, Apr 2029 = 29,
  // ...). The Planner's own start month (at most the current month) may be
  // earlier; the server works the calendar out again for it, so the page must
  // send the list with ITS anchor: never null (that would make the server
  // keep 2026-12's numbers as the owner's own months: from a 2026-06 start,
  // month 6 is Nov 2026, six months before the May 2027 Bakrid), and never
  // re-counted.
  const FARM_MONTHS = [6, 18, 29, 41, 53, 64, 76, 87, 99, 111];
  const CALIBRATED = {
    ...DEFAULTS,
    meta: { ...DEFAULTS.meta, start_year_month: "2026-12" },
    herd: { does: 61, bucks: 3 },
    sales: { ...DEFAULTS.sales, festival_sale_months: FARM_MONTHS, festival_months_anchor: "2026-12" },
  };
  type SaveBody = {
    name: string;
    notes?: string;
    start_year_month: string;
    targets: unknown[];
    assumptions: Document;
  };

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`)); // 11:30 IST
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("plans and saves the farm-records calendar with its own anchor from the form's start month", async () => {
    const { runs } = registerApi();
    const saves: SaveBody[] = [];
    server.use(
      http.get("/api/simulation/calibration", () =>
        HttpResponse.json({
          assumptions: CALIBRATED,
          evidence: [],
          warnings: [],
          coverage_score: 0.4,
          reference_date: TODAY,
          lookback_months: 24,
        }),
      ),
      http.post("/api/planner/plans", async ({ request }) => {
        const body = (await request.json()) as SaveBody;
        saves.push(body);
        return HttpResponse.json(
          {
            id: 21,
            farm_id: 1,
            name: body.name,
            notes: body.notes ?? "",
            start_year_month: body.start_year_month,
            targets: body.targets,
            assumptions: body.assumptions,
            valid: true,
            validation_error: null,
            revision: 1,
            created_at: "2026-12-12T06:00:00Z",
            updated_at: "2026-12-12T06:00:00Z",
          },
          { status: 201 },
        );
      }),
    );
    toastMocks.success.mockClear();
    const user = userEvent.setup();
    renderWithProviders(<PlannerPage />, createTestQueryClient());
    expect(await screen.findByText("Sale targets")).toBeInTheDocument();
    expect(startInput()).toHaveValue("2026-12");
    await user.click(await screen.findByRole("button", { name: "Use farm records" }));
    await waitFor(() =>
      expect(toastMocks.success).toHaveBeenCalledWith(
        "Calibrated 0 assumptions from your farm records.",
      ),
    );
    await user.click(screen.getByRole("button", { name: "Add target" }));

    await user.click(screen.getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0].assumptions.meta?.start_year_month).toBe("2026-12");
    expect(runs[0].assumptions.sales?.festival_sale_months).toEqual(FARM_MONTHS);
    expect(runs[0].assumptions.sales?.festival_months_anchor).toBe("2026-12");

    // The owner's unit started in June: one ordinary edit of the start month.
    fireEvent.change(startInput(), { target: { value: "2026-06" } });
    await user.click(screen.getByRole("button", { name: "Plan" }));
    await waitFor(() => expect(runs).toHaveLength(2));
    expect(runs[1].assumptions.meta?.start_year_month).toBe("2026-06");
    expect(runs[1].assumptions.sales?.festival_sale_months).toEqual(FARM_MONTHS);
    expect(runs[1].assumptions.sales?.festival_months_anchor).toBe("2026-12");

    await user.type(screen.getByLabelText("Plan name"), "Farm records");
    await user.click(screen.getByRole("button", { name: "Save plan" }));
    await waitFor(() => expect(saves).toHaveLength(1));
    expect(saves[0].start_year_month).toBe("2026-06");
    expect(saves[0].assumptions.meta?.start_year_month).toBe("2026-06");
    expect(saves[0].assumptions.sales?.festival_sale_months).toEqual(FARM_MONTHS);
    expect(saves[0].assumptions.sales?.festival_months_anchor).toBe("2026-12");
  });
});
