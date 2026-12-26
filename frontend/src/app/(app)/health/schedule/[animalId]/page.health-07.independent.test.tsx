/**
 * health-07, independent tester: the schedule page's tier lines and status
 * chips on the rows the implementer's tests leave out.
 *
 * - A conditional programme with a dose still covering the animal reads
 *   "Done" and keeps its tier line; lapsed, it reads "Upcoming", never the
 *   destructive "Overdue" tint.
 * - A core row past its upper age (no dose) is the neutral "Not needed" chip
 *   with no tier line.
 * - A tier this client does not know (a newer server) renders the row with
 *   no tier line instead of breaking the page.
 * - A dose given too young next to a completed course still says it does not
 *   count, on the phone cards too, in English and Telugu.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ScheduleRowOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import VaccinationSchedulePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/schedule/11",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({ animalId: "11" }),
}));

const OVERDUE_TINT = "bg-destructive/[0.04]";

function row(overrides: Partial<ScheduleRowOut>): ScheduleRowOut {
  return {
    template_id: 1,
    template_name: "FMD",
    timing_note: null,
    first_due: "2026-05-15",
    booster_due: null,
    last_done: null,
    next_due: null,
    status: "OVERDUE",
    programme_tier: "CORE",
    below_min_age_dose: false,
    ...overrides,
  };
}

function serve(rows: unknown[]) {
  server.use(
    http.get("/api/health/schedule/:animalId", () => HttpResponse.json({ animal_id: 11, rows })),
  );
}

async function desktopRow(name: string): Promise<HTMLElement> {
  await screen.findByRole("table");
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  return within(table).getByText(name).closest("tr") as HTMLElement;
}

function phoneCard(name: string): HTMLElement {
  const cards = document.querySelector('[class~="md:hidden"]') as HTMLElement;
  const label = within(cards).getByText(name);
  return label.closest('div[class*="rounded-xl"]') as HTMLElement;
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("the schedule page's tier rows (health-07, independent)", () => {
  it("keeps a conditional programme's tier line when a dose covers it, and never tints it overdue", async () => {
    serve([
      row({
        template_id: 4,
        template_name: "Haemorrhagic Septicaemia (HS)",
        status: "DONE",
        programme_tier: "CONDITIONAL",
        last_done: "2026-06-01",
        next_due: "2027-06-01",
      }),
      row({
        template_id: 9,
        template_name: "Anthrax",
        status: "UPCOMING",
        programme_tier: "CONDITIONAL",
        last_done: "2025-05-01",
        next_due: "2026-05-01",
      }),
    ]);
    renderWithProviders(<VaccinationSchedulePage />);
    const hs = await desktopRow("Haemorrhagic Septicaemia (HS)");
    expect(within(hs).getByText(en["health.schedule.statusDone"])).toBeInTheDocument();
    expect(within(hs).getByTestId("schedule-tier-4")).toHaveTextContent(
      en["health.schedule.tierConditional"],
    );
    expect(within(hs).queryByTestId("schedule-status-not-applicable")).toBeNull();
    const anthrax = await desktopRow("Anthrax");
    expect(within(anthrax).getByText(en["health.schedule.statusUpcoming"])).toBeInTheDocument();
    expect(within(anthrax).queryByText(en["health.schedule.statusOverdue"])).toBeNull();
    expect(anthrax).not.toHaveClass(OVERDUE_TINT);
    expect(phoneCard("Anthrax")).not.toHaveClass(OVERDUE_TINT);
    expect(within(phoneCard("Anthrax")).getByTestId("schedule-tier-9")).toHaveAttribute(
      "data-tier",
      "CONDITIONAL",
    );
  });

  it("shows a core row past its upper age as the neutral chip with no tier line", async () => {
    serve([
      row({
        template_id: 13,
        template_name: "Kid-only vaccine",
        status: "NOT_APPLICABLE",
        programme_tier: "CORE",
        first_due: "2026-02-15",
      }),
    ]);
    renderWithProviders(<VaccinationSchedulePage />);
    const kidOnly = await desktopRow("Kid-only vaccine");
    expect(within(kidOnly).getByTestId("schedule-status-not-applicable")).toHaveTextContent(
      en["health.schedule.statusNotApplicable"],
    );
    expect(within(kidOnly).queryByTestId("schedule-tier-13")).toBeNull();
    expect(kidOnly).not.toHaveClass(OVERDUE_TINT);
  });

  it("renders a row whose tier this client does not know with no tier line", async () => {
    serve([
      {
        template_id: 21,
        template_name: "Seasonal vaccine",
        timing_note: null,
        first_due: null,
        booster_due: null,
        last_done: null,
        next_due: null,
        status: "NOT_APPLICABLE",
        programme_tier: "SEASONAL",
        below_min_age_dose: false,
      },
      row({ template_id: 1, template_name: "FMD" }),
    ]);
    renderWithProviders(<VaccinationSchedulePage />);
    const seasonal = await desktopRow("Seasonal vaccine");
    expect(within(seasonal).queryByTestId("schedule-tier-21")).toBeNull();
    expect(within(seasonal).getByTestId("schedule-status-not-applicable")).toBeInTheDocument();
    // The rest of the page is still there.
    const fmd = await desktopRow("FMD");
    expect(within(fmd).getByText(en["health.schedule.statusOverdue"])).toBeInTheDocument();
  });

  it("says a too-young dose does not count next to a completed course, in Telugu too", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    serve([
      row({
        template_id: 2,
        template_name: "PPR",
        status: "DONE",
        below_min_age_dose: true,
        last_done: "2026-05-20",
        next_due: "2029-05-20",
      }),
      row({
        template_id: 7,
        template_name: "Tetanus (TT)",
        status: "NOT_APPLICABLE",
        programme_tier: "TRIGGERED",
      }),
      row({
        template_id: 8,
        template_name: "Black Quarter",
        status: "NOT_APPLICABLE",
        programme_tier: "ADVISORY",
      }),
    ]);
    renderWithProviders(
      <LanguageProvider>
        <VaccinationSchedulePage />
      </LanguageProvider>,
    );
    const ppr = await desktopRow("PPR");
    expect(within(ppr).getByText(te["health.schedule.statusDone"] ?? "missing")).toBeInTheDocument();
    expect(within(ppr).getByTestId("schedule-below-min-age-2")).toHaveTextContent(
      te["health.schedule.belowMinAgeDose"] ?? "missing",
    );
    expect(within(phoneCard("PPR")).getByTestId("schedule-below-min-age-2")).toHaveTextContent(
      te["health.schedule.belowMinAgeDose"] ?? "missing",
    );
    const tetanus = await desktopRow("Tetanus (TT)");
    expect(within(tetanus).getByTestId("schedule-tier-7")).toHaveTextContent(
      te["health.schedule.tierTriggered"] ?? "missing",
    );
    expect(within(tetanus).getByTestId("schedule-status-not-applicable")).toHaveTextContent(
      te["health.schedule.statusNotApplicable"] ?? "missing",
    );
    const blackQuarter = await desktopRow("Black Quarter");
    expect(within(blackQuarter).getByTestId("schedule-tier-8")).toHaveTextContent(
      te["health.schedule.tierAdvisory"] ?? "missing",
    );
    // No English left on a Telugu page's tier lines.
    expect(within(tetanus).queryByText(en["health.schedule.tierTriggered"])).toBeNull();
  });
});
