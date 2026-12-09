/**
 * health-fu-05 independent verification: the round panel's also-stops
 * warning before an exclusion (an exclusion is per round and animal, so it
 * stops every vaccine the round still asks the animal for).
 *
 * Aimed at what the implementer's file does not pin:
 * - an animal lacking exactly two of three vaccines: only those two are
 *   named, in the round's order (not the one already recorded);
 * - an animal with every vaccine recorded, and any animal on a one-vaccine
 *   round, get no warning;
 * - a target ticked on one page of the list keeps its warning after the
 *   operator pages on, and the exclusion still sends it;
 * - after a successful exclusion the selection, and so the warning, is gone;
 * - the Telugu catalog entry keeps both placeholders and renders the Telugu
 *   vaccine names with the tag.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { programmeLabel } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const TASK_ID = 73;
const THREE_MONTH = ["FMD", "PPR", "Goat Pox"];

function target(animalId: number, tag: string, covered: string[] = []): HealthRoundTargetOut {
  return {
    animal_id: animalId,
    animal_tag: tag,
    animal_status: "ACTIVE",
    current_bucket: "MALE_KIDS",
    covered_components: covered,
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2026-11-25T00:30:00Z",
    also_asked_by: [],
    pregnancy_notes: [],
  };
}

function round(overrides: Partial<HealthRoundOut>): HealthRoundOut {
  return {
    task_id: TASK_ID,
    task_status: "PENDING",
    initialized: true,
    snapshot_at: "2026-11-25T00:30:00Z",
    required_components: THREE_MONTH,
    total_targets: 1,
    excluded_targets: 0,
    covered_targets: 0,
    remaining_units: 3,
    available_additions: 0,
    quarantine_animals: 0,
    quarantine_joins_on_release: false,
    young_stock_animals: 0,
    young_stock_gap_components: [],
    young_stock_min_age_months: null,
    limit: 50,
    offset: 0,
    targets: [],
    ...overrides,
  };
}

function fill(template: string, values: Record<string, string>): string {
  return Object.entries(values).reduce(
    (out, [key, value]) => out.split(`{${key}}`).join(value),
    template,
  );
}

function renderPanel(pages: (offset: number) => HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const excluded: unknown[] = [];
  const offsets: number[] = [];
  server.use(
    http.get(`/api/health/rounds/${TASK_ID}`, ({ request }) => {
      const offset = Number(new URL(request.url).searchParams.get("offset") ?? "0");
      offsets.push(offset);
      return HttpResponse.json(pages(offset));
    }),
    http.post(`/api/health/rounds/${TASK_ID}/exclusions`, async ({ request }) => {
      excluded.push(await request.json());
      return HttpResponse.json(pages(0));
    }),
  );
  renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={TASK_ID} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
  return { excluded, offsets };
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("the also-stops warning names exactly what the exclusion costs (health-fu-05)", () => {
  it("names only the two vaccines still lacking, in the round's order", async () => {
    const user = userEvent.setup();
    renderPanel(() => round({ targets: [target(4, "G-4", ["PPR"])] }));
    await screen.findByText("G-4");

    await user.click(screen.getByTestId("round-target-4"));

    expect(screen.getByTestId("round-exclude-also-stops-4")).toHaveTextContent(
      `Excluding G-4 also stops this round asking for ${programmeLabel("FMD", "en")}, `
        + `${programmeLabel("Goat Pox", "en")}.`,
    );
    expect(screen.getByTestId("round-exclude-also-stops-4").textContent).not.toContain(
      programmeLabel("PPR", "en"),
    );
  });

  it("stays quiet for an animal with every vaccine recorded", async () => {
    const user = userEvent.setup();
    renderPanel(() => round({ targets: [target(5, "G-5", ["FMD", "PPR", "Goat Pox"])] }));
    await screen.findByText("G-5");

    await user.click(screen.getByTestId("round-target-5"));

    expect(screen.getByTestId("round-target-5")).toBeChecked();
    expect(screen.queryByTestId("round-exclude-also-stops")).not.toBeInTheDocument();
  });

  it("never warns on a one-vaccine round", async () => {
    const user = userEvent.setup();
    renderPanel(() => round({ required_components: ["PPR"], targets: [target(6, "G-6")] }));
    await screen.findByText("G-6");

    await user.click(screen.getByTestId("round-target-6"));

    expect(screen.getByTestId("round-target-6")).toBeChecked();
    expect(screen.queryByTestId("round-exclude-also-stops")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-exclude-all-doses")).not.toBeInTheDocument();
    expect(screen.getByTestId("round-exclude")).not.toHaveAttribute("aria-describedby");
  });

  it("keeps the warning for a target ticked on an earlier page, and still sends it", async () => {
    const user = userEvent.setup();
    const firstPage = Array.from({ length: 50 }, (_, index) =>
      target(100 + index, `P1-${index}`, ["FMD", "PPR", "Goat Pox"]));
    firstPage[0] = target(100, "P1-0");
    const secondPage = [target(200, "P2-0", ["FMD", "PPR", "Goat Pox"])];
    const { excluded, offsets } = renderPanel((offset) => round({
      total_targets: 51,
      offset,
      targets: offset === 0 ? firstPage : secondPage,
    }));
    await screen.findByText("P1-0");

    await user.click(screen.getByTestId("round-target-100"));
    expect(screen.getByTestId("round-exclude-also-stops-100")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: en["pagination.next"] }));
    await screen.findByText("P2-0");
    expect(offsets).toContain(50);
    expect(screen.queryByText("P1-0")).not.toBeInTheDocument();

    expect(screen.getByTestId("round-exclude-also-stops-100")).toHaveTextContent(
      `Excluding P1-0 also stops this round asking for ${programmeLabel("FMD", "en")}, `
        + `${programmeLabel("PPR", "en")}, ${programmeLabel("Goat Pox", "en")}.`,
    );
    await user.type(screen.getByTestId("round-reason"), "Weak, vet to see");
    await user.click(screen.getByTestId("round-exclude"));
    await waitFor(() => expect(excluded).toEqual([
      { animal_ids: [100], reason: "Weak, vet to see" },
    ]));
  });

  it("clears the warning once the exclusion is recorded", async () => {
    const user = userEvent.setup();
    const { excluded } = renderPanel(() => round({ targets: [target(7, "G-7")] }));
    await screen.findByText("G-7");
    await user.click(screen.getByTestId("round-target-7"));
    expect(screen.getByTestId("round-exclude-also-stops-7")).toBeInTheDocument();

    await user.type(screen.getByTestId("round-reason"), "PPR given by the seller, no card");
    await user.click(screen.getByTestId("round-exclude"));

    await waitFor(() => expect(excluded).toHaveLength(1));
    await waitFor(() =>
      expect(screen.queryByTestId("round-exclude-also-stops")).not.toBeInTheDocument());
    expect(screen.getByTestId("round-target-7")).not.toBeChecked();
  });
});

describe("the Telugu warning (health-fu-05)", () => {
  it("keeps both placeholders in the catalog", () => {
    const entry = te["health.round.excludeAlsoStops"] ?? "";
    expect(entry).toContain("{tag}");
    expect(entry).toContain("{components}");
    // No English words outside the placeholders.
    expect(entry.replaceAll("{tag}", "").replaceAll("{components}", "")).not.toMatch(/[A-Za-z]{3,}/);
  });

  it("names the tag and the Telugu vaccine names still lacking", async () => {
    const user = userEvent.setup();
    renderPanel(() => round({ targets: [target(8, "G-8", ["FMD"])] }), "te");
    await screen.findByText("G-8");

    await user.click(screen.getByTestId("round-target-8"));

    const line = await screen.findByTestId("round-exclude-also-stops-8");
    expect(line).toHaveTextContent(fill(te["health.round.excludeAlsoStops"] ?? "", {
      tag: "G-8",
      components: ["PPR", "Goat Pox"].map((item) => programmeLabel(item, "te")).join(", "),
    }));
    expect(line.textContent).not.toContain(programmeLabel("FMD", "te"));
    expect(line.textContent).not.toContain("Excluding");
  });
});
