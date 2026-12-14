/**
 * planning-17, independent: the Simulation editor's floor for the adult buck
 * (the highest yearling weight x (1 + young-male weight premium)) follows the
 * weight curve as well as the buck and the premium, reads in Telugu, never
 * refuses a buck that the farm calibration lifted to exactly that floor, and
 * the premium's help names the buck instead of leaking a placeholder.
 *
 * Floors below are derived by hand from the curve each test loads:
 * 26.5 x 1.1 = 29.15 kg, 26.3 x 1.1 = 28.93 kg, 27 x 1.1 = 29.7 kg,
 * 26.5 x 1.3 = 34.45 kg and 30.7 x 1.1 = 33.77 kg.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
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

const CURVE = [2.5, 4.5, 6.5, 8.5, 10.5, 12.5, 14.5, 16.5, 18.5, 20.5, 22.5, 24.5, 26.5];

/** The backend's _MALE_ADULT_WEIGHT_FLOOR_METHOD (services/simulation_calibration.py). */
const FLOOR_METHOD =
  "Raised to the heaviest calibrated yearling weight plus the young-male weight premium, " +
  "so an adult male never weighs less than a young male";

function document(growth: Record<string, unknown>) {
  return {
    meta: { horizon_months: 60, start_year_month: "2026-01" },
    herd: { does: 50, bucks: 2, foundation_flock_state: "open" },
    finance: { interest_rate_annual: 0.12 },
    growth: {
      birth_weight_kg: 2.5,
      adult_weight_doe_kg: 32,
      adult_weight_buck_kg: 34,
      weight_by_age_months: CURVE,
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
        previous_value: 33,
        calibrated_value: 30.7 * 1.1,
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

describe("Simulation editor: adult buck floor (planning-17, independent)", () => {
  it("follows the 12-month weight, not only the buck and the premium", async () => {
    const user = await renderLoaded({ adult_weight_buck_kg: 29 });
    // 29 kg is above the 26.5 kg yearling but under its 29.15 kg male yearling.
    expect(alerts()).toContain(floorMessage("en", 29.15));
    expect(runButton("en")).toBeDisabled();

    await user.click(screen.getByText("Growth", { selector: "summary" }));
    const curve = field("sim-growth-weight_by_age_months");
    // A lighter yearling (26.3 kg) lowers the floor to 28.93 kg, under the buck.
    fireEvent.change(curve, { target: { value: [...CURVE.slice(0, 12), 26.3].join(", ") } });
    await waitFor(() =>
      expect(alerts().some((text) => text.startsWith("Adult buck weight must be at least"))).toBe(
        false,
      ),
    );
    expect(runButton("en")).toBeEnabled();

    // A heavier yearling (27 kg) lifts it to 29.7 kg, over the buck again.
    fireEvent.change(curve, { target: { value: [...CURVE.slice(0, 12), 27].join(", ") } });
    await waitFor(() => expect(alerts()).toContain(floorMessage("en", 29.7)));
    expect(runButton("en")).toBeDisabled();
  });

  it("names the floor in Telugu with the buck word and clears it in Telugu", async () => {
    const user = await renderLoaded({ young_male_weight_premium: 0.3 }, { language: "te" });
    // 26.5 x 1.3 = 34.45 kg, over the 34 kg buck.
    const message = floorMessage("te", 34.45);
    expect(message).toContain("మగ మేక");
    expect(message).toContain("34.45");
    expect(message).not.toMatch(/\{\w+\}/);
    expect(alerts()).toContain(message);
    expect(runButton("te")).toBeDisabled();

    await user.click(screen.getByText("పెరుగుదల", { selector: "summary" }));
    const buck = field("sim-growth-adult_weight_buck_kg");
    await user.clear(buck);
    await user.type(buck, "34.45");
    await waitFor(() => expect(alerts()).not.toContain(message));
    expect(alerts().some((text) => text.includes("34.45"))).toBe(false);
    expect(runButton("te")).toBeEnabled();
  });

  it("never refuses a buck the calibration lifted to exactly the floor, and shows why in Telugu", async () => {
    const calibratedCurve = [...CURVE.slice(0, 12), 30.7];
    const user = await renderLoaded(
      {},
      {
        language: "te",
        calibrated: document({
          weight_by_age_months: calibratedCurve,
          adult_weight_doe_kg: 33,
          // The calibration's float product, exactly as the backend computes it.
          adult_weight_buck_kg: 30.7 * 1.1,
        }),
      },
    );
    expect(runButton("te")).toBeEnabled();
    await user.click(
      screen.getByRole("button", { name: translate("te", "simulation.action.calibrateFromFarm") }),
    );
    const methodText = translate("te", "simulation.evidence.method.adultMaleWeightFloor");
    expect(await screen.findByText(methodText)).toBeInTheDocument();
    expect(screen.queryByText(FLOOR_METHOD)).not.toBeInTheDocument();
    expect(alerts()).not.toContain(floorMessage("te", 33.77));
    expect(alerts().some((text) => text.includes("33.77"))).toBe(false);
    expect(runButton("te")).toBeEnabled();
  });

  it.each(["en", "te"] as const)(
    "explains the premium in %s with the buck word and no raw placeholder",
    async (language) => {
      const user = await renderLoaded({}, { language });
      await user.click(
        screen.getByText(language === "en" ? "Growth" : "పెరుగుదల", { selector: "summary" }),
      );
      const premium = field("sim-growth-young_male_weight_premium");
      const row = premium.closest("div.space-y-1\\.5") as HTMLElement;
      expect(row).not.toBeNull();
      await user.click(within(row).getByRole("button"));
      const dialog = screen.getByRole("dialog");
      const body = dialog.textContent ?? "";
      expect(body).not.toMatch(/\{\w+\}/);
      const buckWord = translate(language, "simulation.token.buck");
      expect(body).toContain(
        translate(language, "simulation.help.field.growth.young_male_weight_premium", {
          maleAdult: buckWord,
        }),
      );
      expect(body).toContain(language === "en" ? "12 months" : "12 నెలల");
    },
  );
});

/* --- round 2: the editor names the server's own figure -------------------------
 * The floor is min(yearling x (1 + premium), 1000 kg), the 1000 kg cap being
 * the buck field's own ceiling. The figure named is that floor rounded UP to
 * the hundredth, the same figure the server's refusal names
 * (backend tests/test_planning_17_independent.py posts these very cases):
 *   26.37 x 1.13 = 29.7981 -> 29.8      25.61234 x 1.1 = 28.173574 -> 28.18
 *   31.33 x 1.17 = 36.6561 -> 36.66     909.09 x 1.1 = 999.999 -> 1000
 *   666.67 x 1.5 = 1000.005, over the cap -> 1000
 */

/** 13 non-decreasing weights from 2.5 kg at birth to `yearling` at 12 months. */
function risingTo(yearling: number): number[] {
  const early = Array.from(
    { length: 12 },
    (_, month) => Math.round((2.5 + ((yearling - 2.5) * month) / 12) * 1e4) / 1e4,
  );
  return [...early, yearling];
}

const NAMED_FLOORS: ReadonlyArray<readonly [number, number, number]> = [
  [26.37, 0.13, 29.8],
  [25.61234, 0.1, 28.18],
  [31.33, 0.17, 36.66],
  [909.09, 0.1, 1000],
  [666.67, 0.5, 1000],
];

describe("Simulation editor: the floor it names is the server's figure (planning-17, round 2)", () => {
  it.each(NAMED_FLOORS)(
    "a %s kg yearling at a %s premium names %s kg, admits it typed and refuses a hundredth under",
    async (yearling, premium, figure) => {
      // The buck starts AT the yearling: the paired check is met, so the only
      // alert is the male floor's.
      const user = await renderLoaded({
        birth_weight_kg: 2.5,
        weight_by_age_months: risingTo(yearling),
        adult_weight_doe_kg: yearling,
        adult_weight_buck_kg: yearling,
        young_male_weight_premium: premium,
      });
      expect(alerts()).toEqual([floorMessage("en", figure)]);
      expect(runButton("en")).toBeDisabled();

      await user.click(screen.getByText("Growth", { selector: "summary" }));
      const buck = field("sim-growth-adult_weight_buck_kg");
      await user.clear(buck);
      await user.type(buck, String(figure));
      await waitFor(() => expect(alerts()).toEqual([]));
      expect(runButton("en")).toBeEnabled();

      await user.clear(buck);
      await user.type(buck, (figure - 0.01).toFixed(2));
      await waitFor(() => expect(alerts()).toEqual([floorMessage("en", figure)]));
      expect(runButton("en")).toBeDisabled();
    },
  );

  it("names the same rounded-up figure in Telugu, never the raw product", async () => {
    await renderLoaded(
      {
        birth_weight_kg: 2.5,
        weight_by_age_months: risingTo(26.37),
        adult_weight_doe_kg: 26.37,
        adult_weight_buck_kg: 29.79,
        young_male_weight_premium: 0.13,
      },
      { language: "te" },
    );
    const message = floorMessage("te", 29.8);
    expect(message).toContain("29.8");
    expect(message).not.toMatch(/\{\w+\}/);
    expect(alerts()).toEqual([message]);
    expect(alerts().some((text) => text.includes("29.798"))).toBe(false);
    expect(runButton("te")).toBeDisabled();
  });

  it("moves the floor as the premium is typed, both up past the buck and back under it", async () => {
    // Defaults: a 26.5 kg yearling, a 34 kg buck and a 10% premium (29.15 kg).
    const user = await renderLoaded({});
    expect(alerts()).toEqual([]);
    await user.click(screen.getByText("Growth", { selector: "summary" }));
    const premium = field("sim-growth-young_male_weight_premium");
    await user.clear(premium);
    await user.type(premium, "0.37");
    // 26.5 x 1.37 = 36.305 kg, over the 34 kg buck: named 36.31.
    await waitFor(() => expect(alerts()).toEqual([floorMessage("en", 36.31)]));
    expect(runButton("en")).toBeDisabled();
    await user.clear(premium);
    await user.type(premium, "0.28");
    // 26.5 x 1.28 = 33.92 kg, under the 34 kg buck.
    await waitFor(() => expect(alerts()).toEqual([]));
    expect(runButton("en")).toBeEnabled();
  });
});
