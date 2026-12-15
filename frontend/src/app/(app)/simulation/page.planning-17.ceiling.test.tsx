/**
 * planning-17, remediation: the Simulation editor's floor for the adult buck
 * never passes the buck field's own 1000 kg maximum.
 *
 * The floor is the highest yearling weight x (1 + young-male weight premium),
 * capped at the 1000 kg ceiling every live weight in a simulation document
 * carries (MAX_SIMULATION_WEIGHT_KG, the server's MAX_WEIGHT_KG; the server's
 * male_yearling_weight_kg caps it the same way). A farm whose records hold a
 * mis-keyed 950 kg yearling calibrates to a 950 kg curve with the buck on
 * that 1000 kg cap; uncapped, the editor named 950 x 1.1 = 1045 kg and refused
 * the calibration's own document, and 700 x 1.5 = 1050 kg named a figure the
 * buck field itself does not accept.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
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

const CALIBRATION_PERMS = [
  "simulation.view",
  "simulation.manage",
  "animals.view",
  "breeding.view",
  "kidding.view",
  "feeding.view",
  "finance.view",
];

/** The backend's _MALE_ADULT_WEIGHT_FLOOR_METHOD (services/simulation_calibration.py). */
const FLOOR_METHOD =
  "Raised to the heaviest calibrated yearling weight plus the young-male weight premium, " +
  "so an adult male never weighs less than a young male";

/** What 'Use farm records' answers for three 12-month records keyed 950 kg:
 * a 950 kg curve and doe, and the buck on the 1000 kg cap (950 x 1.1 = 1045 kg
 * is over it). */
const HEAVY_GROWTH = {
  birth_weight_kg: 950,
  weight_by_age_months: Array<number>(13).fill(950),
  adult_weight_doe_kg: 950,
  adult_weight_buck_kg: 1000,
  young_male_weight_premium: 0.1,
};

function document(growth: Record<string, unknown>) {
  return {
    meta: { horizon_months: 60, start_year_month: "2026-01" },
    herd: { does: 50, bucks: 2, foundation_flock_state: "open" },
    finance: { interest_rate_annual: 0.12 },
    growth: {
      birth_weight_kg: 2.5,
      adult_weight_doe_kg: 32,
      adult_weight_buck_kg: 34,
      weight_by_age_months: [2.5, 4.5, 6.5, 8.5, 10.5, 12.5, 14.5, 16.5, 18.5, 20.5, 22.5, 24.5, 26.5],
      young_male_weight_premium: 0.1,
      ...growth,
    },
  };
}

function calibration(assumptions: Record<string, unknown>) {
  return {
    assumptions,
    evidence: [
      {
        path: "growth.adult_weight_buck_kg",
        previous_value: 35,
        calibrated_value: 1000,
        sample_size: 5,
        confidence: "low",
        method: FLOOR_METHOD,
        source: "weight_records",
        period_start: "2024-12-13",
        period_end: "2026-12-13",
      },
    ],
    warnings: [],
    coverage_score: 0.14,
    reference_date: "2026-12-13",
    lookback_months: 24,
  };
}

async function renderLoaded(
  growth: Record<string, unknown>,
  {
    language = "en",
    calibrated,
  }: { language?: Language; calibrated?: Record<string, unknown> } = {},
) {
  server.use(
    permissionsHandler(CALIBRATION_PERMS),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(document(growth))),
    http.get("/api/simulation/scenarios", () =>
      HttpResponse.json({ items: [], total: 0, limit: 20, offset: 0 }),
    ),
  );
  if (calibrated)
    server.use(
      http.get("/api/simulation/calibration", () => HttpResponse.json(calibration(calibrated))),
    );
  localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <SimulationPage />
    </LanguageProvider>,
  );
  await screen.findByLabelText(language === "en" ? "Horizon Months" : "కాల పరిమితి నెలలు");
  return user;
}

function field(id: string): HTMLInputElement {
  const element = globalThis.document.getElementById(id);
  expect(element).not.toBeNull();
  return element as HTMLInputElement;
}

function floorMessage(language: Language, min: number): string {
  return translate(language, "simulation.validation.adultMaleWeight", {
    male: language === "en" ? "buck" : translate("te", "simulation.token.buck"),
    min,
  });
}

function alerts(): string[] {
  return screen.queryAllByRole("alert").map((alert) => alert.textContent ?? "");
}

function runButton(language: Language) {
  return screen.getByRole("button", {
    name: translate(language, "simulation.action.runSimulation"),
  });
}

afterEach(() => {
  localStorage.clear();
  globalThis.document.documentElement.lang = "en";
  toastMocks.error.mockClear();
  toastMocks.success.mockClear();
});

describe("Simulation editor: the adult buck floor stops at the 1000 kg ceiling (planning-17)", () => {
  it("admits the calibration's heavy document with the buck on the 1000 kg cap", async () => {
    await renderLoaded(HEAVY_GROWTH);
    // 950 x 1.1 = 1045 kg is over the ceiling, so the floor is 1000 kg: met.
    expect(alerts()).toEqual([]);
    expect(alerts().some((text) => text.includes("1045"))).toBe(false);
    expect(runButton("en")).toBeEnabled();
  });

  it.each(["en", "te"] as const)(
    "names 1000 kg, never 1050, and accepts a 1000 kg buck typed in %s",
    async (language) => {
      const user = await renderLoaded(
        {
          birth_weight_kg: 700,
          weight_by_age_months: Array<number>(13).fill(700),
          adult_weight_doe_kg: 700,
          adult_weight_buck_kg: 990,
          young_male_weight_premium: 0.5,
        },
        { language },
      );
      // 700 x 1.5 = 1050 kg, over the buck field's own 1000 kg maximum: the
      // floor named is the 1000 kg cap.
      const message = floorMessage(language, 1000);
      expect(message).toContain("1000");
      expect(alerts()).toContain(message);
      expect(alerts().some((text) => text.includes("1050"))).toBe(false);
      expect(runButton(language)).toBeDisabled();

      await user.click(
        screen.getByText(language === "en" ? "Growth" : "పెరుగుదల", { selector: "summary" }),
      );
      const buck = field("sim-growth-adult_weight_buck_kg");
      expect(buck).toHaveAttribute("max", "1000");
      await user.clear(buck);
      await user.type(buck, "1000");
      await waitFor(() => expect(alerts()).toEqual([]));
      expect(runButton(language)).toBeEnabled();
    },
  );

  it("takes 'Use farm records' with the buck on the cap, and says why in Telugu", async () => {
    const user = await renderLoaded(
      {},
      { language: "te", calibrated: document(HEAVY_GROWTH) },
    );
    expect(runButton("te")).toBeEnabled();
    await user.click(
      screen.getByRole("button", { name: translate("te", "simulation.action.calibrateFromFarm") }),
    );
    expect(
      await screen.findByText(translate("te", "simulation.evidence.method.adultMaleWeightFloor")),
    ).toBeInTheDocument();
    expect(screen.queryByText(FLOOR_METHOD)).not.toBeInTheDocument();
    expect(alerts()).toEqual([]);
    expect(runButton("te")).toBeEnabled();
  });
});
