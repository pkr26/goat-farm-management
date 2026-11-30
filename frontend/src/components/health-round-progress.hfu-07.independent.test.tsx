/**
 * hfu-07 independent verification of the round panel's "Left the herd" line.
 *
 * Aims at what the implementer's tests do not pin:
 * - a round a departure closed (DONE): the departed rows still say so, inside
 *   their own row, next to the stored exclusion reason, and nothing on the
 *   closed round is selectable or editable;
 * - the exact wording, with no raw placeholder, no English status word in
 *   Telugu and no English "Left the herd" in the Telugu line;
 * - the line follows the animal's status only: an active row never shows it,
 *   whether or not it is excluded or dosed.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function row(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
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
    added_at: "2026-03-01T00:30:00Z",
    also_asked_by: [],
    ...overrides,
  };
}

/** The 1 March CCPP round: one adult dosed, one kid died, one doe sold after
 *  her dose, one buck culled. The last departure closed it. */
const closedRound: HealthRoundOut = {
  task_id: 92,
  task_status: "DONE",
  initialized: true,
  snapshot_at: "2026-03-01T00:30:00Z",
  required_components: ["CCPP"],
  total_targets: 4,
  excluded_targets: 2,
  covered_targets: 2,
  remaining_units: 0,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    row({ animal_id: 1, animal_tag: "ADULT-1", covered_components: ["CCPP"] }),
    row({
      animal_id: 2,
      animal_tag: "KID-2",
      animal_status: "DEAD",
      current_bucket: "FEMALE_KIDS",
      exclusion_reason: "Left the herd: dead on 2026-03-14",
      excluded_by_id: 7,
      excluded_at: "2026-03-14T06:00:00Z",
    }),
    row({ animal_id: 3, animal_tag: "DOE-3", animal_status: "SOLD", covered_components: ["CCPP"] }),
    row({
      animal_id: 4,
      animal_tag: "BUCK-4",
      animal_status: "CULLED",
      current_bucket: "BREEDING_BUCKS",
      exclusion_reason: "Left the herd: culled on 2026-03-20",
      excluded_by_id: 7,
      excluded_at: "2026-03-20T06:00:00Z",
    }),
  ],
};

/** An open round: an active adult excluded by hand, an active dosed adult. */
const openRound: HealthRoundOut = {
  ...closedRound,
  task_id: 93,
  task_status: "PENDING",
  total_targets: 3,
  excluded_targets: 1,
  covered_targets: 1,
  remaining_units: 1,
  targets: [
    row({ animal_id: 11, animal_tag: "LAME-11", exclusion_reason: "Lame, the vet said wait",
      excluded_by_id: 7, excluded_at: "2026-03-02T06:00:00Z" }),
    row({ animal_id: 12, animal_tag: "DOSED-12", covered_components: ["CCPP"] }),
    row({ animal_id: 13, animal_tag: "OWED-13" }),
  ],
};

function renderPanel(body: HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get(`/api/health/rounds/${body.task_id}`, () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={body.task_id} component="" onComponentChange={vi.fn()}
        onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

/** The <li> of one target row. */
function targetRow(animalId: number): HTMLElement {
  const item = screen.getByTestId(`round-target-${animalId}`).closest("li");
  expect(item).not.toBeNull();
  return item as HTMLElement;
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("a round a departure closed (hfu-07 independent)", () => {
  it("still says who left, in their own rows, beside the stored reason, and nothing is editable", async () => {
    renderPanel(closedRound);
    const dead = await screen.findByTestId("round-target-left-2");
    expect(dead).toHaveTextContent(/^Left the herd: Dead$/);
    expect(within(targetRow(2)).getByTestId("round-target-left-2")).toBe(dead);
    expect(within(targetRow(2)).getByText("Exclusion reason: Left the herd: dead on 2026-03-14"))
      .toBeInTheDocument();
    expect(within(targetRow(3)).getByTestId("round-target-left-3")).toHaveTextContent(/^Left the herd: Sold$/);
    expect(within(targetRow(3)).queryByText(/Exclusion reason/)).not.toBeInTheDocument();
    expect(within(targetRow(4)).getByTestId("round-target-left-4")).toHaveTextContent(/^Left the herd: Culled$/);
    expect(within(targetRow(1)).queryByText(/Left the herd/)).not.toBeInTheDocument();
    // A closed round takes no cohort change, departed or not.
    for (const id of [1, 2, 3, 4]) expect(screen.getByTestId(`round-target-${id}`)).toBeDisabled();
    expect(screen.queryByTestId("round-reason")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-exclude")).not.toBeInTheDocument();
  });

  it("says it in Telugu with no English status word, no English line and no raw placeholder", async () => {
    renderPanel(closedRound, "te");
    const dead = await screen.findByTestId("round-target-left-2");
    expect(dead).toHaveTextContent(/^మంద నుండి వెళ్లిపోయింది: మరణించింది$/);
    expect(screen.getByTestId("round-target-left-3")).toHaveTextContent(/^మంద నుండి వెళ్లిపోయింది: అమ్మబడింది$/);
    expect(screen.getByTestId("round-target-left-4")).toHaveTextContent(/^మంద నుండి వెళ్లిపోయింది: తొలగించబడింది$/);
    for (const id of [2, 3, 4]) {
      const line = screen.getByTestId(`round-target-left-${id}`);
      expect(line.textContent).not.toMatch(/[A-Za-z{}]/);
    }
    expect(screen.getByTestId("round-target-left-2")).toHaveAttribute("data-status", "DEAD");
    expect(screen.getByTestId("round-target-left-3")).toHaveAttribute("data-status", "SOLD");
    expect(screen.getByTestId("round-target-left-4")).toHaveAttribute("data-status", "CULLED");
    expect(screen.queryByTestId("round-target-left-1")).not.toBeInTheDocument();
  });
});

describe("an open round with only active animals (hfu-07 independent)", () => {
  it("never shows the line for an active row, excluded by hand, dosed or still owed", async () => {
    renderPanel(openRound);
    await screen.findByText("OWED-13");
    for (const id of [11, 12, 13]) {
      expect(screen.queryByTestId(`round-target-left-${id}`)).not.toBeInTheDocument();
    }
    expect(screen.queryByText(/Left the herd/)).not.toBeInTheDocument();
    expect(within(targetRow(11)).getByText("Exclusion reason: Lame, the vet said wait")).toBeInTheDocument();
    expect(screen.getByTestId("round-target-11")).toBeDisabled();
    expect(screen.getByTestId("round-target-13")).toBeEnabled();
  });
});
