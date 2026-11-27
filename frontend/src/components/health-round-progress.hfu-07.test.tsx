/**
 * hfu-07: a round's target row says when its animal has left the herd.
 *
 * A death, sale or cull takes the animal off every open herd round that still
 * asks it for a dose (the server records the exclusion). The row of an animal
 * that is no longer ACTIVE says so in the worker's language ("Left the herd:
 * Dead"), so nobody goes looking for it in a pen. An active animal's row says
 * nothing of the kind.
 */

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 1,
    animal_tag: "ADULT-1",
    animal_status: "ACTIVE",
    current_bucket: "FOUNDATION",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2026-01-01T00:30:00Z",
    also_asked_by: [],
    ...overrides,
  };
}

const round: HealthRoundOut = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-01-01T00:30:00Z",
  required_components: ["CCPP"],
  total_targets: 4,
  excluded_targets: 2,
  covered_targets: 1,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    target({ animal_id: 1, animal_tag: "ADULT-1" }),
    target({
      animal_id: 2,
      animal_tag: "KID-DEAD",
      animal_status: "DEAD",
      current_bucket: "FEMALE_KIDS",
      exclusion_reason: "Left the herd: dead on 2026-03-14",
      excluded_by_id: 7,
      excluded_at: "2026-03-14T06:00:00Z",
    }),
    target({
      animal_id: 3,
      animal_tag: "DOE-SOLD",
      animal_status: "SOLD",
      exclusion_reason: "Left the herd: sold on 2026-03-15",
      excluded_by_id: 7,
      excluded_at: "2026-03-15T06:00:00Z",
    }),
    // Dosed before it was culled: still a covered member, no exclusion.
    target({ animal_id: 4, animal_tag: "DOE-CULLED", animal_status: "CULLED", covered_components: ["CCPP"] }),
  ],
};

function renderPanel(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/health/rounds/91", () => HttpResponse.json(round)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("a target that left the herd (hfu-07)", () => {
  it("says the animal left the herd, with its status, and says nothing for an active animal", async () => {
    renderPanel();
    expect(await screen.findByTestId("round-target-left-2")).toHaveTextContent("Left the herd: Dead");
    expect(screen.getByTestId("round-target-left-3")).toHaveTextContent("Left the herd: Sold");
    expect(screen.getByTestId("round-target-left-4")).toHaveTextContent("Left the herd: Culled");
    expect(screen.getByTestId("round-target-left-2")).toHaveAttribute("data-status", "DEAD");
    expect(screen.queryByTestId("round-target-left-1")).not.toBeInTheDocument();
    expect(en["health.round.targetLeft"]).toBe("Left the herd: {status}");
  });

  it("says it in Telugu with the Telugu status word", async () => {
    renderPanel("te");
    expect(await screen.findByTestId("round-target-left-2")).toHaveTextContent(
      "మంద నుండి వెళ్లిపోయింది: మరణించింది",
    );
    expect(screen.getByTestId("round-target-left-3")).toHaveTextContent(
      "మంద నుండి వెళ్లిపోయింది: అమ్మబడింది",
    );
    expect(screen.getByTestId("round-target-left-4")).toHaveTextContent(
      "మంద నుండి వెళ్లిపోయింది: తొలగించబడింది",
    );
    expect(screen.queryByTestId("round-target-left-1")).not.toBeInTheDocument();
    expect(te["health.round.targetLeft"]).toBe("మంద నుండి వెళ్లిపోయింది: {status}");
  });

  it("keeps an excluded departed row unselectable and a dosed departed row selectable", async () => {
    renderPanel();
    await screen.findByTestId("round-target-left-2");
    expect(screen.getByTestId("round-target-2")).toBeDisabled();
    expect(screen.getByTestId("round-target-3")).toBeDisabled();
    // The owner may still exclude by hand a departed member no departure
    // excluded (a round stuck before hfu-07, or one dosed before it left).
    expect(screen.getByTestId("round-target-4")).toBeEnabled();
  });
});
