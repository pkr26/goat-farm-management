/**
 * herd-vaccines-01-cadence (HV-F04): the schedule page shows each programme's
 * timing note in the worker's language, on the table and the phone cards:
 * the seeded PPR note in Telugu (with its needle rule), and a note the owner
 * edited as the server sends it.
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

function row(overrides: Partial<ScheduleRowOut>): ScheduleRowOut {
  return {
    template_id: 1,
    template_name: "PPR",
    timing_note: en["health.programmeNote.ppr"],
    first_due: "2026-05-15",
    booster_due: null,
    last_done: null,
    next_due: null,
    status: "UPCOMING",
    programme_tier: "CORE",
    below_min_age_dose: false,
    ...overrides,
  };
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("the schedule page's programme notes (herd-vaccines-01-cadence)", () => {
  it("reads the seeded note in Telugu and an edited one as sent", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(
      http.get("/api/health/schedule/:animalId", () => HttpResponse.json({
        animal_id: 11,
        rows: [
          row({}),
          row({ template_id: 4, template_name: "Goat Pox", timing_note: "Our vet's own note" }),
        ],
      })),
    );
    renderWithProviders(
      <LanguageProvider>
        <VaccinationSchedulePage />
      </LanguageProvider>,
    );
    await screen.findByRole("table");
    const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
    const cards = document.querySelector('[class~="md:hidden"]') as HTMLElement;
    for (const surface of [table, cards]) {
      expect(within(surface).getByText(te["health.programmeNote.ppr"]!)).toBeInTheDocument();
      expect(within(surface).getByText("Our vet's own note")).toBeInTheDocument();
      expect(within(surface).queryByText(en["health.programmeNote.ppr"])).not.toBeInTheDocument();
    }
    expect(te["health.programmeNote.ppr"]).toContain("ప్రతి మేకకు కొత్త సూది");
  });

  it("reads the server's English in an English session", async () => {
    server.use(
      http.get("/api/health/schedule/:animalId", () =>
        HttpResponse.json({ animal_id: 11, rows: [row({})] })),
    );
    renderWithProviders(<VaccinationSchedulePage />);
    await screen.findByRole("table");
    const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
    expect(within(table).getByText(en["health.programmeNote.ppr"])).toBeInTheDocument();
  });
});
