/**
 * planning-02: the Simulation editor's two Qurbani-age fields. The Bakrid
 * premium is paid only for animals of at least sales.festival_min_age_months
 * (12 by default: a Qurbani goat must have completed a year) and within
 * sales.festival_uplift_scope ('males', the default: young males and cull
 * bucks; 'all' adds does). The minimum age is a whole number of months 0-24
 * (the backend's bounds), the scope a two-choice select, both with help,
 * a unit line, Telugu labels, and both reach the run request.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { SimulationAssumptions } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { simulationFieldHelp } from "@/lib/simulation-field-help";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import SimulationPage from "./page";

vi.mock("@/lib/toast", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/simulation",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const DEFAULTS = {
  meta: { horizon_months: 60, start_year_month: "2026-01" },
  herd: { does: 50, bucks: 2, foundation_flock_state: "open" },
  finance: { interest_rate_annual: 0.12 },
  sales: {
    eid_price_uplift: 0.35,
    festival_min_age_months: 12,
    festival_uplift_scope: "males",
    festival_hold_months: 5,
  },
};

async function renderLoaded(options: { telugu?: boolean } = {}) {
  const runs: { assumptions: SimulationAssumptions }[] = [];
  server.use(
    permissionsHandler(["simulation.view", "simulation.manage"]),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(DEFAULTS)),
    http.get("/api/simulation/scenarios", () =>
      HttpResponse.json({ items: [], total: 0, limit: 20, offset: 0 }),
    ),
    http.post("/api/simulation/run", async ({ request }) => {
      runs.push((await request.json()) as (typeof runs)[number]);
      return HttpResponse.json({ detail: "Captured for the test." }, { status: 422 });
    }),
  );
  if (options.telugu) {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <SimulationPage />
      </LanguageProvider>,
    );
    expect(await screen.findByLabelText("కాల పరిమితి నెలలు")).toBeInTheDocument();
  } else {
    renderWithProviders(<SimulationPage />);
    expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
  }
  return runs;
}

describe("SimulationPage Qurbani-age festival fields (planning-02)", () => {
  it("edits the minimum age as whole months 0-24, with its unit and help", async () => {
    window.localStorage.clear();
    const user = userEvent.setup();
    const runs = await renderLoaded();
    await user.click(screen.getByText("Sales"));
    const age = screen.getByLabelText("Festival Min Age Months");
    expect(age).toHaveAttribute("min", "0");
    expect(age).toHaveAttribute("max", "24");
    expect(age).toHaveAttribute("step", "1");
    expect(age).toHaveAttribute("data-unit", "months; 0 = any age");
    expect(screen.getByText("Unit: months; 0 = any age")).toBeInTheDocument();

    for (const bad of ["25", "-1", "12.5"]) {
      fireEvent.change(age, { target: { value: bad } });
      expect(age, bad).toHaveAttribute("aria-invalid", "true");
      expect(screen.getByRole("button", { name: "Run simulation" })).toBeDisabled();
    }
    fireEvent.change(age, { target: { value: "0" } });
    expect(age).not.toHaveAttribute("aria-invalid", "true");
    fireEvent.click(screen.getByRole("button", { name: "Run simulation" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0].assumptions.sales?.festival_min_age_months).toBe(0);

    await user.click(
      screen.getByRole("button", {
        name: `${translate("en", "simulation.accessibility.explainField", { label: "Festival Min Age Months" })}?`,
      }),
    );
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/a Qurbani goat must have completed one year/)).toBeInTheDocument();
  });

  it("picks the scope from a two-choice select and sends it", async () => {
    window.localStorage.clear();
    const user = userEvent.setup();
    const runs = await renderLoaded();
    await user.click(screen.getByText("Sales"));
    const scope = screen.getByLabelText("Festival Uplift Scope");
    expect(scope).toHaveTextContent("Males (and cull bucks)");
    await user.click(scope);
    expect(await screen.findByRole("option", { name: "Males (and cull bucks)" })).toBeInTheDocument();
    await user.click(screen.getByRole("option", { name: "All animals" }));
    expect(screen.getByLabelText("Festival Uplift Scope")).toHaveTextContent("All animals");

    fireEvent.click(screen.getByRole("button", { name: "Run simulation" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0].assumptions.sales?.festival_uplift_scope).toBe("all");
  });

  it("labels both fields in Telugu without English left over", async () => {
    await renderLoaded({ telugu: true });
    const user = userEvent.setup();
    await user.click(screen.getByText("అమ్మకాలు"));
    expect(screen.getByLabelText("పండుగ కనిష్ఠ వయస్సు నెలలు")).toBeInTheDocument();
    expect(screen.getByLabelText("పండుగ పెరుగుదల వర్తించే జంతువులు")).toHaveTextContent(
      "మగ మేకలు (తొలగించే మగ మేకలు కూడా)",
    );
    window.localStorage.clear();
  });

  it("explains both fields in both languages, the hold's age test included", () => {
    const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
      translate("en", key, vars);
    const te = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
      translate("te", key, vars);
    for (const path of ["sales.festival_min_age_months", "sales.festival_uplift_scope"]) {
      expect(simulationFieldHelp(path, farmVocabulary, en)?.help.body, path).toMatch(/Qurbani/);
      expect(simulationFieldHelp(path, farmVocabulary, te)?.help.body, path).toContain("ఖుర్బానీ");
      // The untranslated fallback reads the same English.
      expect(simulationFieldHelp(path, farmVocabulary)?.help.body, path).toBe(
        simulationFieldHelp(path, farmVocabulary, en)?.help.body,
      );
    }
    const hold = simulationFieldHelp("sales.festival_hold_months", farmVocabulary, en)!.help.body;
    expect(hold).toContain("but only if they will be at least the festival minimum age");
    expect(hold).toContain("5 (the default) carries a 9-month finisher to 12–14 months");
    const uplift = simulationFieldHelp("sales.eid_price_uplift", farmVocabulary, en)!.help.body;
    expect(uplift).not.toContain("not culls");
    expect(uplift).toContain("cull bucks included");
  });
});
