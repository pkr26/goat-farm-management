/**
 * herd-round-deferrals-and-spacing, independent tester (verification round
 * 4): the round panel's line for an ask a person's decision on another list
 * ended (RI12 as revised in round 3, HealthRoundTargetOut.ended_elsewhere).
 *
 * The round-3 tests name a declared list by its English title. Here the
 * decision was recorded on an owed-doses list, which the board names by its
 * title key: the line must name that list in the crew's language (the same
 * title the board shows), with the kind's label and the vet's reason, and
 * keep the round's other vaccine asked. A kind an older client does not know
 * is shown as sent.
 */

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { EndedElsewhereOut, HealthRoundOut, HealthRoundTargetOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { programmeLabel, resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const TASK = 312;
const OWED_TASK = 77;
const REASON = "Vet: reaction to FMD last season";

function ended(overrides: Partial<EndedElsewhereOut> = {}): EndedElsewhereOut {
  return {
    component: "FMD",
    task_id: OWED_TASK,
    title_key: "owed_vaccine_dose_session",
    title_args: {
      session: "2026-08-15",
      components: ["FMD"],
      animal_ids: [5],
      part: 1,
      parts: 1,
      due_date: "2026-08-15",
      festival: null,
    },
    title: "Owed FMD doses (2026-08-15) — listed animals only: English fallback",
    exclusion_kind: "NOT_ELIGIBLE",
    reason: REASON,
    recorded_at: "2026-09-02T04:30:00Z",
    ...overrides,
  };
}

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 5,
    animal_tag: "DOE-5",
    animal_status: "ACTIVE",
    current_bucket: "FOUNDATION",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2026-09-01T00:30:00Z",
    also_asked_by: [],
    deferrals: [],
    ...overrides,
  };
}

/** A whole-herd [FMD, PPR] round on which DOE-5's FMD ask was ended by the
 *  vet's decision on the owed FMD list; her PPR is still asked. */
function round(endedAsks: EndedElsewhereOut[]): HealthRoundOut {
  return {
    task_id: TASK,
    task_status: "PENDING",
    initialized: true,
    snapshot_at: "2026-09-01T00:30:00Z",
    required_components: ["FMD", "PPR"],
    total_targets: 2,
    excluded_targets: 0,
    covered_targets: 0,
    remaining_units: 3,
    available_additions: 0,
    quarantine_animals: 0,
    young_stock_animals: 0,
    young_stock_gap_components: [],
    young_stock_min_age_months: 4,
    limit: 50,
    offset: 0,
    deferred_targets: 0,
    deferred_units: 0,
    open_disease_holds: [],
    open_disease_hold_count: 0,
    targets: [
      target({ ended_elsewhere: endedAsks }),
      target({ animal_id: 6, animal_tag: "DOE-6" }),
    ],
  };
}

function renderPanel(body: HealthRoundOut, language: "en" | "te") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get(`/api/health/rounds/${TASK}`, () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={TASK} component="" onComponentChange={vi.fn()}
        onCohortChange={vi.fn()} isOwner={false} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("an ask ended by a decision on an owed-doses list", () => {
  it.each(["en", "te"] as const)(
    "names the owed list as the board does, the kind and the reason, and only that vaccine (%s)",
    async (language) => {
      renderPanel(round([ended()]), language);
      const line = await screen.findByTestId("round-target-ended-5-FMD");
      const catalog: Readonly<Partial<Record<string, string>>> = language === "en" ? en : te;
      const owedTitle = resolveTaskTitle(ended(), language);
      expect(owedTitle).not.toBe(ended().title);
      expect(line).toHaveTextContent(owedTitle);
      expect(line).toHaveTextContent(catalog["health.round.exclusionKind.NOT_ELIGIBLE"] ?? "missing");
      expect(line).toHaveTextContent(REASON);
      expect(line).toHaveTextContent(programmeLabel("FMD", language));
      expect(line).toHaveAttribute("data-kind", "NOT_ELIGIBLE");
      expect(line.textContent).not.toContain("English fallback");
      // Her PPR is still asked on this round: no line for it, and the other
      // goat has none at all.
      expect(screen.queryByTestId("round-target-ended-5-PPR")).not.toBeInTheDocument();
      expect(screen.queryByTestId(/^round-target-ended-6-/)).not.toBeInTheDocument();
    },
  );

  it("shows a kind an older client does not know as the server sent it", async () => {
    renderPanel(round([ended({ exclusion_kind: "VET_LATER_KIND", title_key: null, title: "Vet's list" })]), "en");
    const line = await screen.findByTestId("round-target-ended-5-FMD");
    expect(line).toHaveTextContent("VET_LATER_KIND");
    expect(line).toHaveTextContent("Vet's list");
    expect(line).toHaveTextContent(REASON);
  });
});
