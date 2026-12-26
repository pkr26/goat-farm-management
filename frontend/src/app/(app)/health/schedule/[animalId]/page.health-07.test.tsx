/**
 * health-07 (register H07-TIERS, H07-VALUES): an animal's schedule page shows
 * a programme the farm does not give by age (conditional, triggered or
 * advisory, or past its upper age) as a neutral "Not needed" chip with a line
 * saying when it is given, never as Overdue; and a dose given too young says
 * it does not count. In English and Telugu.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ScheduleRowOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import VaccinationSchedulePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/schedule/7",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({ animalId: "7" }),
}));

function row(overrides: Partial<ScheduleRowOut>): ScheduleRowOut {
  return {
    template_id: 1,
    template_name: "FMD",
    timing_note: null,
    first_due: "2026-05-01",
    booster_due: null,
    last_done: null,
    next_due: null,
    status: "OVERDUE",
    programme_tier: "CORE",
    below_min_age_dose: false,
    ...overrides,
  };
}

const ROWS: ScheduleRowOut[] = [
  row({ template_id: 1, template_name: "FMD", below_min_age_dose: true, last_done: "2026-02-10" }),
  row({
    template_id: 2,
    template_name: "Haemorrhagic Septicaemia (HS)",
    status: "NOT_APPLICABLE",
    programme_tier: "CONDITIONAL",
  }),
  row({ template_id: 3, template_name: "Deworming", status: "NOT_APPLICABLE", programme_tier: "TRIGGERED" }),
  row({ template_id: 4, template_name: "Johne's Disease", status: "NOT_APPLICABLE", programme_tier: "ADVISORY" }),
  row({
    template_id: 5,
    template_name: "Tetanus (TT)",
    status: "UPCOMING",
    programme_tier: "TRIGGERED",
    last_done: "2025-01-01",
    next_due: "2026-01-01",
  }),
];

async function desktopRow(name: string): Promise<HTMLElement> {
  await screen.findByRole("table");
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  return within(table).getByText(name).closest("tr") as HTMLElement;
}

describe("the schedule page's programme tiers (health-07)", () => {
  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  beforeEach(() => {
    server.use(
      http.get("/api/health/schedule/:animalId", () =>
        HttpResponse.json({ animal_id: 7, rows: ROWS }),
      ),
    );
  });

  it("shows a programme not given by age as a neutral 'Not needed' chip with its tier line", async () => {
    renderWithProviders(<VaccinationSchedulePage />);
    const hs = await desktopRow("Haemorrhagic Septicaemia (HS)");
    const chip = within(hs).getByTestId("schedule-status-not-applicable");
    expect(chip).toHaveTextContent(en["health.schedule.statusNotApplicable"]);
    // Neutral, never the destructive overdue tint.
    expect(chip).not.toHaveClass("bg-destructive/10");
    expect(hs).not.toHaveClass("bg-destructive/[0.04]");
    expect(within(hs).getByTestId("schedule-tier-2")).toHaveAttribute("data-tier", "CONDITIONAL");
    expect(within(hs).getByTestId("schedule-tier-2")).toHaveTextContent(
      en["health.schedule.tierConditional"],
    );
    const deworming = await desktopRow("Deworming");
    expect(within(deworming).getByTestId("schedule-tier-3")).toHaveTextContent(
      en["health.schedule.tierTriggered"],
    );
    const johnes = await desktopRow("Johne's Disease");
    expect(within(johnes).getByTestId("schedule-tier-4")).toHaveTextContent(
      en["health.schedule.tierAdvisory"],
    );
  });

  it("gives a core row no tier line and flags a dose given too young", async () => {
    renderWithProviders(<VaccinationSchedulePage />);
    const fmd = await desktopRow("FMD");
    expect(within(fmd).queryByTestId("schedule-tier-1")).toBeNull();
    expect(within(fmd).getByTestId("schedule-below-min-age-1")).toHaveTextContent(
      en["health.schedule.belowMinAgeDose"],
    );
    expect(within(fmd).getByText(en["health.schedule.statusOverdue"])).toBeInTheDocument();
    // A lapsed triggered programme reads Upcoming, never Overdue.
    const tetanus = await desktopRow("Tetanus (TT)");
    expect(within(tetanus).getByText(en["health.schedule.statusUpcoming"])).toBeInTheDocument();
    expect(tetanus).not.toHaveClass("bg-destructive/[0.04]");
  });

  it("says the same on the phone cards", async () => {
    renderWithProviders(<VaccinationSchedulePage />);
    await screen.findByRole("table");
    const cards = document.querySelector('[class~="md:hidden"]') as HTMLElement;
    expect(within(cards).getAllByTestId("schedule-status-not-applicable")).toHaveLength(3);
    expect(within(cards).getByTestId("schedule-below-min-age-1")).toBeInTheDocument();
  });

  it("reads in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <VaccinationSchedulePage />
      </LanguageProvider>,
    );
    const hs = await desktopRow("Haemorrhagic Septicaemia (HS)");
    expect(within(hs).getByTestId("schedule-status-not-applicable")).toHaveTextContent(
      te["health.schedule.statusNotApplicable"] ?? "missing",
    );
    expect(within(hs).getByTestId("schedule-tier-2")).toHaveTextContent(
      te["health.schedule.tierConditional"] ?? "missing",
    );
    const fmd = await desktopRow("FMD");
    expect(within(fmd).getByTestId("schedule-below-min-age-1")).toHaveTextContent(
      te["health.schedule.belowMinAgeDose"] ?? "missing",
    );
  });

  it("treats a row from an older server (no tier) as core", async () => {
    server.use(
      http.get("/api/health/schedule/:animalId", () =>
        HttpResponse.json({
          animal_id: 7,
          rows: [
            {
              template_id: 9,
              template_name: "PPR",
              timing_note: null,
              first_due: null,
              booster_due: null,
              last_done: null,
              next_due: null,
              status: "UNKNOWN",
            },
          ],
        }),
      ),
    );
    renderWithProviders(<VaccinationSchedulePage />);
    const ppr = await desktopRow("PPR");
    expect(within(ppr).queryByTestId("schedule-tier-9")).toBeNull();
    expect(within(ppr).queryByTestId("schedule-below-min-age-9")).toBeNull();
  });
});
