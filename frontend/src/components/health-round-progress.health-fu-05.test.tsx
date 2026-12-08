/**
 * health-fu-05: an exclusion is per round and animal, not per vaccine. The
 * server drops every component of the round for an excluded target, so
 * excluding a grower from the 3-month kids' round over one unproven seller's
 * dose (PPR) would silently drop his FMD and Goat Pox too. Before the
 * exclusion is sent, the panel names every component the round still asks
 * the selected animal for, when there are two or more; an animal lacking
 * only one gets no such line (the exclusion costs it nothing else).
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { programmeLabel } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress, excludeAlsoStops } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const THREE_MONTH = ["FMD", "PPR", "Goat Pox"];

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 17,
    animal_tag: "G-17",
    animal_status: "ACTIVE",
    current_bucket: "MALE_KIDS",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2026-11-25T00:30:00Z",
    also_asked_by: [],
    pregnancy_notes: [],
    ...overrides,
  };
}

const kidsRound: HealthRoundOut = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-11-25T00:30:00Z",
  required_components: THREE_MONTH,
  total_targets: 2,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 4,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: false,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    // Lacks all three: excluding him over PPR would stop FMD and Goat Pox too.
    target({}),
    // FMD and Goat Pox already recorded: only PPR is left to stop.
    target({ animal_id: 18, animal_tag: "G-18", covered_components: ["FMD", "Goat Pox"] }),
  ],
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(body: HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const excluded: unknown[] = [];
  server.use(
    http.get("/api/health/rounds/91", () => HttpResponse.json(body)),
    http.post("/api/health/rounds/91/exclusions", async ({ request }) => {
      excluded.push(await request.json());
      return HttpResponse.json(body);
    }),
  );
  renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
  return { excluded };
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("excluding an animal that still lacks several of the round's vaccines (health-fu-05)", () => {
  it("names every vaccine the exclusion also stops, before it is sent", async () => {
    const user = userEvent.setup();
    const { excluded } = renderPanel(kidsRound);
    await screen.findByText("G-17");
    expect(screen.queryByTestId("round-exclude-also-stops")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("round-target-17"));

    const warning = screen.getByTestId("round-exclude-also-stops");
    expect(warning).toHaveAttribute("data-tone", "warning");
    expect(screen.getByTestId("round-exclude-also-stops-17")).toHaveTextContent(
      `Excluding G-17 also stops this round asking for ${programmeLabel("FMD", "en")}, `
        + `${programmeLabel("PPR", "en")}, ${programmeLabel("Goat Pox", "en")}.`,
    );
    const describedBy = (screen.getByTestId("round-exclude").getAttribute("aria-describedby") ?? "")
      .split(" ");
    expect(describedBy).toContain(warning.id);
    // health-fu-03's round-wide note stays.
    expect(describedBy).toContain(screen.getByTestId("round-exclude-all-doses").id);
    expect(excluded).toEqual([]);

    // The warning informs; the exclusion still goes through as before.
    await user.type(screen.getByTestId("round-reason"), "PPR given by the seller, no card");
    await user.click(screen.getByTestId("round-exclude"));
    await waitFor(() => expect(excluded).toEqual([
      { animal_ids: [17], reason: "PPR given by the seller, no card" },
    ]));
  });

  it("says it in Telugu", async () => {
    const user = userEvent.setup();
    renderPanel(kidsRound, "te");
    await screen.findByText("G-17");
    await user.click(screen.getByTestId("round-target-17"));
    await waitFor(() =>
      expect(screen.getByTestId("round-exclude-also-stops-17")).toHaveTextContent(
        fill(te["health.round.excludeAlsoStops"] ?? "", {
          tag: "G-17",
          components: THREE_MONTH.map((item) => programmeLabel(item, "te")).join(", "),
        }),
      ),
    );
    expect(screen.getByTestId("round-exclude-also-stops-17").textContent).not.toContain("Excluding");
  });

  it("stays quiet for an animal lacking only the vaccine it is excluded from", async () => {
    const user = userEvent.setup();
    renderPanel(kidsRound);
    await screen.findByText("G-18");
    await user.click(screen.getByTestId("round-target-18"));
    expect(screen.getByTestId("round-target-18")).toBeChecked();
    expect(screen.queryByTestId("round-exclude-also-stops")).not.toBeInTheDocument();
    expect(screen.getByTestId("round-exclude").getAttribute("aria-describedby")).toBe(
      screen.getByTestId("round-exclude-all-doses").id,
    );
  });

  it("names only the animals it costs, when both are selected", async () => {
    const user = userEvent.setup();
    renderPanel(kidsRound);
    await screen.findByText("G-17");
    await user.click(screen.getByTestId("round-target-18"));
    await user.click(screen.getByTestId("round-target-17"));
    expect(screen.getByTestId("round-exclude-also-stops-17")).toBeInTheDocument();
    expect(screen.queryByTestId("round-exclude-also-stops-18")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("round-target-17"));
    expect(screen.queryByTestId("round-exclude-also-stops")).not.toBeInTheDocument();
  });

  it("names the missing vaccines in a two-dose herd round too", async () => {
    const user = userEvent.setup();
    const ET = "Enterotoxaemia (ET)";
    const HS = "Haemorrhagic Septicaemia (HS)";
    renderPanel({
      ...kidsRound,
      required_components: [ET, HS],
      targets: [target({ animal_id: 5, animal_tag: "Q4-DOE", current_bucket: "PREGNANCY_LATE" })],
    });
    await screen.findByText("Q4-DOE");
    await user.click(screen.getByTestId("round-target-5"));
    expect(screen.getByTestId("round-exclude-also-stops-5")).toHaveTextContent(
      `Excluding Q4-DOE also stops this round asking for ${programmeLabel(ET, "en")}, `
        + `${programmeLabel(HS, "en")}.`,
    );
  });
});

describe("excludeAlsoStops", () => {
  it("reads a target on the page fresh, and one ticked on another page as it was seen", () => {
    const onPage = [target({ animal_id: 1, animal_tag: "ON", covered_components: ["FMD"] })];
    const seen = {
      1: { tag: "ON", covered: [] },
      2: { tag: "OFF", covered: ["PPR"] },
      3: { tag: "DONE-2", covered: ["FMD", "Goat Pox"] },
    };
    expect(excludeAlsoStops(THREE_MONTH, [1, 2, 3, 4], onPage, seen)).toEqual([
      { animalId: 1, tag: "ON", components: ["PPR", "Goat Pox"] },
      { animalId: 2, tag: "OFF", components: ["FMD", "Goat Pox"] },
    ]);
    expect(excludeAlsoStops(["Deworming"], [1], [target({ animal_id: 1 })], {})).toEqual([]);
  });
});
