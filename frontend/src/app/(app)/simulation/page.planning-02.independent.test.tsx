/**
 * planning-02 (domain-osmanabadi-telangana-9), independent check of the
 * Simulation editor's Qurbani-age fields. The implementer's test loads the
 * defaults ('males', 12) and edits them in English. These start from a
 * scenario the server sends with the 'all' scope and a 10-month minimum and
 * check that the editor shows those values (never the defaults), sends them
 * back unchanged, and that the Telugu session shows the unit line, both
 * options and the help in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { SimulationAssumptions } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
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

const SERVER_DEFAULTS = {
  meta: { horizon_months: 60, start_year_month: "2026-01" },
  herd: { does: 50, bucks: 2, foundation_flock_state: "open" },
  finance: { interest_rate_annual: 0.12 },
  sales: {
    eid_price_uplift: 0.35,
    festival_min_age_months: 10,
    festival_uplift_scope: "all",
    festival_hold_months: 5,
  },
};

async function renderLoaded(language: "en" | "te") {
  const runs: { assumptions: SimulationAssumptions }[] = [];
  server.use(
    permissionsHandler(["simulation.view", "simulation.manage"]),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi"], systems: ["stall_fed"] }),
    ),
    http.get("/api/simulation/defaults", () => HttpResponse.json(SERVER_DEFAULTS)),
    http.get("/api/simulation/scenarios", () =>
      HttpResponse.json({ items: [], total: 0, limit: 20, offset: 0 }),
    ),
    http.post("/api/simulation/run", async ({ request }) => {
      runs.push((await request.json()) as (typeof runs)[number]);
      return HttpResponse.json({ detail: "Captured for the test." }, { status: 422 });
    }),
  );
  if (language === "te") {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <SimulationPage />
      </LanguageProvider>,
    );
    expect(await screen.findByLabelText("కాల పరిమితి నెలలు")).toBeInTheDocument();
  } else {
    window.localStorage.clear();
    renderWithProviders(<SimulationPage />);
    expect(await screen.findByText("Horizon Months")).toBeInTheDocument();
  }
  return runs;
}

describe("Simulation editor Qurbani-age fields from a saved setting (planning-02, independent)", () => {
  it("shows the server's 'all' scope and 10-month minimum and sends them back unchanged", async () => {
    const user = userEvent.setup();
    const runs = await renderLoaded("en");
    await user.click(screen.getByText("Sales"));
    expect(screen.getByLabelText("Festival Min Age Months")).toHaveValue(10);
    expect(screen.getByLabelText("Festival Uplift Scope")).toHaveTextContent("All animals");

    await user.click(screen.getByRole("button", { name: "Run simulation" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0].assumptions.sales?.festival_min_age_months).toBe(10);
    expect(runs[0].assumptions.sales?.festival_uplift_scope).toBe("all");
    expect(runs[0].assumptions.sales?.festival_hold_months).toBe(5);
  });

  it("switches the scope back to males and sends 'males'", async () => {
    const user = userEvent.setup();
    const runs = await renderLoaded("en");
    await user.click(screen.getByText("Sales"));
    await user.click(screen.getByLabelText("Festival Uplift Scope"));
    await user.click(await screen.findByRole("option", { name: "Males (and cull bucks)" }));
    await user.click(screen.getByRole("button", { name: "Run simulation" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0].assumptions.sales?.festival_uplift_scope).toBe("males");
    expect(runs[0].assumptions.sales?.festival_min_age_months).toBe(10);
  });

  it("shows the unit line, both options and the help in Telugu", async () => {
    const user = userEvent.setup();
    await renderLoaded("te");
    await user.click(screen.getByText("అమ్మకాలు"));
    const age = screen.getByLabelText("పండుగ కనిష్ఠ వయస్సు నెలలు");
    expect(age).toHaveValue(10);
    expect(
      screen.getByText(translate("te", "simulation.field.unit", { unit: "నెలలు; 0 = ఏ వయస్సైనా" })),
    ).toBeInTheDocument();

    const scope = screen.getByLabelText("పండుగ పెరుగుదల వర్తించే జంతువులు");
    expect(scope).toHaveTextContent("అన్ని మేకలు");
    await user.click(scope);
    expect(
      await screen.findByRole("option", { name: "మగ మేకలు (తొలగించే మగ మేకలు కూడా)" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "అన్ని మేకలు" })).toBeInTheDocument();
    await user.keyboard("{Escape}");

    await user.click(
      screen.getByRole("button", {
        name: `${translate("te", "simulation.accessibility.explainField", { label: "పండుగ కనిష్ఠ వయస్సు నెలలు" })}?`,
      }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/ఖుర్బానీ మేకకు ఒక సంవత్సరం నిండి ఉండాలనే నియమాన్ని/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/Qurbani/)).not.toBeInTheDocument();
    window.localStorage.clear();
  });
});
