/**
 * planning-17: the Simulation editor names the adult buck's floor before the
 * server refuses it. A male grows from the MALE yearling weight (the highest
 * yearling weight plus the young-male weight premium) to the adult buck, so a
 * lighter buck is refused (SimulationAssumptions._adult_weight_above_yearling).
 * The editor applies the same rule and float slack: 26.5 x 1.1 is
 * 29.150000000000002, and the 29.15 kg it names must be accepted.
 */

import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { translate } from "@/lib/i18n";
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

const CURVE = [2.5, 4.5, 6.5, 8.5, 10.5, 12.5, 14.5, 16.5, 18.5, 20.5, 22.5, 24.5, 26.5];

function defaults(growth: Record<string, unknown>) {
  return {
    meta: { horizon_months: 60, start_year_month: "2026-01" },
    herd: { does: 50, bucks: 2, foundation_flock_state: "open" },
    finance: { interest_rate_annual: 0.12 },
    growth: {
      birth_weight_kg: 2.5,
      adult_weight_doe_kg: 32,
      adult_weight_buck_kg: 34,
      weight_by_age_months: CURVE,
      ...growth,
    },
  };
}

async function renderLoaded(growth: Record<string, unknown> = {}) {
  server.use(
    permissionsHandler(["simulation.view", "simulation.manage"]),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(defaults(growth))),
    http.get("/api/simulation/scenarios", () =>
      HttpResponse.json({ items: [], total: 0, limit: 20, offset: 0 }),
    ),
  );
  renderWithProviders(<SimulationPage />);
  expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
}

const floor = (min: string) =>
  `Adult buck weight must be at least ${min} kg (the highest yearling weight plus the ` +
  "young-male weight premium): an adult buck cannot weigh less than a young male.";
const PAIRED = "Adult doe and buck weights must be at least the highest yearling weight.";

describe("SimulationPage adult buck floor (planning-17)", () => {
  it("names the male yearling floor and clears it at that figure", async () => {
    const user = userEvent.setup();
    await renderLoaded({ young_male_weight_premium: 0.1 });
    expect(screen.queryByText(floor("29.15"))).not.toBeInTheDocument();

    await user.click(screen.getByText("Growth"));
    const buck = screen.getByLabelText("Adult Weight Buck Kg");
    // Above the 26.5 kg yearling, so the paired doe/buck message stays away,
    // but under the 29.15 kg male yearling.
    await user.clear(buck);
    await user.type(buck, "29");
    expect(screen.getByText(floor("29.15"))).toBeInTheDocument();
    expect(screen.queryByText(PAIRED)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run simulation" })).toBeDisabled();

    // The figure the message names is accepted despite the float product.
    await user.clear(buck);
    await user.type(buck, "29.15");
    expect(screen.queryByText(floor("29.15"))).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run simulation" })).toBeEnabled();
  });

  it("follows the premium: a 30% premium lifts the floor over a 34 kg buck", async () => {
    const user = userEvent.setup();
    await renderLoaded({ young_male_weight_premium: 0.1 });
    await user.click(screen.getByText("Growth"));
    const premium = screen.getByLabelText("Young Male Weight Premium");
    await user.clear(premium);
    await user.type(premium, "0.3");
    // 26.5 x 1.3 = 34.45 kg.
    expect(screen.getByText(floor("34.45"))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run simulation" })).toBeDisabled();

    await user.clear(premium);
    await user.type(premium, "0.2");
    // 26.5 x 1.2 = 31.8 kg, under the 34 kg buck.
    expect(screen.queryByText(/Adult buck weight must be at least/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run simulation" })).toBeEnabled();
  });

  it("rounds a floor with more decimals up, so the named figure is admitted", async () => {
    // 26.5 x 1.234 = 32.701 kg: the editor names 32.71, never 32.7.
    await renderLoaded({ young_male_weight_premium: 0.234, adult_weight_buck_kg: 32.7 });
    expect(screen.getByText(floor("32.71"))).toBeInTheDocument();
  });

  it("stays out of a growth section with no premium (the paired check covers it)", async () => {
    await renderLoaded({ adult_weight_buck_kg: 27 });
    expect(screen.queryByText(/Adult buck weight must be at least/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run simulation" })).toBeEnabled();
  });

  it("has a Telugu sentence with the same placeholders", () => {
    const te = translate("te", "simulation.validation.adultMaleWeight", {
      male: "మగ మేక",
      min: 29.15,
    });
    expect(te).toMatch(/[ఀ-౿]/);
    expect(te).toContain("29.15");
    expect(te).not.toMatch(/\{\w+\}/);
  });
});
