/**
 * health-fu-03, independent (round 4): a herd ET + HS round's panel names a
 * pregnant doe whose pre-kidding ET + TT is due within 14 days (kind
 * PRE_KIDDING_ET, with that duty's date) before anyone gives the round's ET,
 * in English and Telugu. The server sends the mark only for a doe who still
 * needs a dose here; a row without it says nothing.
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut, PregnancyNoteOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const ET = "Enterotoxaemia (ET)";
const HS = "Haemorrhagic Septicaemia (HS)";
const DUE = addDays(farmToday(), 10);

const OVERLAP: PregnancyNoteOut = {
  animal_id: 7, animal_tag: "PL-110", gestation_day: 110, kind: "PRE_KIDDING_ET", due_date: DUE,
};

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 7,
    animal_tag: "PL-110",
    animal_status: "ACTIVE",
    current_bucket: "PREGNANCY_LATE",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2026-05-01T00:30:00Z",
    also_asked_by: [],
    pregnancy_notes: [],
    ...overrides,
  };
}

const etHsRound: HealthRoundOut = {
  task_id: 93,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-05-01T00:30:00Z",
  required_components: [ET, HS],
  total_targets: 2,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 4,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    target({ pregnancy_notes: [OVERLAP] }),
    target({ animal_id: 8, animal_tag: "OPEN-2", current_bucket: "FOUNDATION" }),
  ],
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(language: "en" | "te") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/health/rounds/93", () => HttpResponse.json(etHsRound)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={93} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("a herd ET + HS round's panel names her pre-kidding ET + TT (health-fu-03, round 4)", () => {
  it("in English, on her row only", async () => {
    renderPanel("en");
    const mark = await screen.findByTestId("round-target-pregnancy-7-PRE_KIDDING_ET");
    expect(mark).toHaveTextContent(
      `Pregnant: her pre-kidding ET + TT is due on ${formatDate(DUE, "en")}. `
        + "Give one ET dose, record it once, and ask the vet which.",
    );
    expect(mark).toHaveAttribute("data-tone", "warning");
    expect(mark).toHaveAttribute("role", "note");
    expect(screen.queryByTestId(/^round-target-pregnancy-8-/)).not.toBeInTheDocument();
  });

  it("in Telugu", async () => {
    renderPanel("te");
    const mark = await screen.findByTestId("round-target-pregnancy-7-PRE_KIDDING_ET");
    await waitFor(() =>
      expect(mark).toHaveTextContent(
        fill(te["health.review.preKiddingEtOverlap"] ?? "", { date: formatDate(DUE, "te") }),
      ),
    );
    expect(mark.textContent).not.toContain("Give one ET dose");
  });
});
