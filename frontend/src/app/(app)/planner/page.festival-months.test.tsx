/**
 * Planner page: the Bakrid calendar follows the plan's start month
 * (planning-01). The page sends the breed defaults with the start month moved
 * to the plan's; the server works the embedded Bakrid calendar out again for
 * that month and reports the calendar months it priced
 * (BackwardPlanReport.festival_year_months), which the page shows beside the
 * evaluation. A festival list of the user's own (a saved plan's) counts from
 * its document's start month, so the page re-counts it from the plan's start.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { farmToday } from "@/lib/format";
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

function currentYearMonth(): string {
  return farmToday().slice(0, 7);
}

function monthsBetween(from: string, to: string): number {
  const [fromYear, fromMonth] = from.split("-").map(Number);
  const [toYear, toMonth] = to.split("-").map(Number);
  return (toYear - fromYear) * 12 + (toMonth - fromMonth);
}

function addMonths(yearMonth: string, months: number): string {
  const [year, month] = yearMonth.split("-").map(Number);
  const total = year * 12 + (month - 1) + months;
  return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, "0")}`;
}

function evaluation() {
  return {
    targets: [
      {
        month: 13,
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
}

function report(festivalYearMonths: string[]) {
  return {
    start_year_month: currentYearMonth(),
    horizon_months: 120,
    targets_echo: [
      { year_month: addMonths(currentYearMonth(), 12), animal_class: "male_grower", count: 20 },
    ],
    plan: {
      before: evaluation(),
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

type PlanBody = {
  assumptions: {
    meta?: { start_year_month?: string };
    sales?: { festival_sale_months?: number[] | null; festival_months_anchor?: string | null };
  };
};

async function renderLoaded(options: { defaults?: unknown; report?: unknown } = {}) {
  const plans: PlanBody[] = [];
  server.use(
    http.get("/api/auth/farms", () => HttpResponse.json(TEST_FARMS)),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed", "semi_intensive"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(options.defaults ?? DEFAULTS)),
    http.get("/api/planner/plans", () =>
      HttpResponse.json({ items: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/planner/plan", async ({ request }) => {
      plans.push((await request.json()) as PlanBody);
      return HttpResponse.json(options.report ?? report(["2027-05", "2028-05", "2029-04"]));
    }),
  );
  const user = userEvent.setup();
  renderWithProviders(<PlannerPage />, createTestQueryClient());
  expect(await screen.findByText("Sale targets")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Add target" }));
  await user.click(screen.getByRole("button", { name: "Plan" }));
  await waitFor(() => expect(plans).toHaveLength(1));
  return { body: plans[0] };
}

describe("PlannerPage Bakrid months", () => {
  it("shows the Bakrid months the plan priced, as calendar months", async () => {
    await renderLoaded();
    const note = await screen.findByTestId("planner-festival-months");
    expect(note).toHaveTextContent("Bakrid months used in this plan: May 2027, May 2028, Apr 2029");
    // Inside the evaluation card, beside the cash figures.
    const card = note.closest("[data-slot='card']") ?? note.parentElement!;
    expect(within(card as HTMLElement).getByText("Additional working capital")).toBeInTheDocument();
  });

  it("says so when the plan prices no Bakrid month", async () => {
    await renderLoaded({ report: report([]) });
    expect(await screen.findByTestId("planner-festival-months")).toHaveTextContent(
      "This plan prices no month at the Bakrid price.",
    );
  });

  it("sends the calendar's list with its anchor, for the server to work out for the plan's start", async () => {
    const { body } = await renderLoaded();
    expect(body.assumptions.meta?.start_year_month).toBe(currentYearMonth());
    expect(body.assumptions.sales?.festival_sale_months).toEqual(PRESET_MONTHS);
    expect(body.assumptions.sales?.festival_months_anchor).toBe("2026-08");
  });

  it("re-counts a list of the user's own from the plan's start month", async () => {
    // May 2027 and May 2028 are months 10 and 22 of a 2026-08 document.
    const own = {
      ...DEFAULTS,
      sales: { ...DEFAULTS.sales, festival_sale_months: [10, 22], festival_months_anchor: null },
    };
    const { body } = await renderLoaded({ defaults: own });
    const shift = monthsBetween("2026-08", currentYearMonth());
    const expected = [10, 22].map((month) => month - shift).filter((month) => month >= 1);
    expect(body.assumptions.sales?.festival_sale_months).toEqual(expected);
    expect(body.assumptions.sales?.festival_months_anchor).toBeNull();
    // The calendar months stay May 2027 / May 2028 from the plan's start.
    for (const [index, month] of expected.entries()) {
      expect(addMonths(currentYearMonth(), month - 1)).toBe(
        ["2027-05", "2028-05"].slice(-expected.length)[index],
      );
    }
  });
});
