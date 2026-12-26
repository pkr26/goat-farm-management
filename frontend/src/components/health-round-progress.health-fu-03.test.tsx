/**
 * health-fu-03: a herd deworming round's panel marks a pregnant doe below
 * gestation day 45 (`pregnancy_notes`, kind NO_BENZIMIDAZOLE): no
 * albendazole; the vet decides, and an exclusion with a reason works as
 * before. The panel and the reviews share one sentence per mark
 * (pregnancyNoteText).
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut, PregnancyNoteOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { programmeLabel } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress, pregnancyNoteText } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const EARLY: PregnancyNoteOut = {
  animal_id: 5, animal_tag: "PE-40", gestation_day: 40, kind: "NO_BENZIMIDAZOLE", due_date: null,
};

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 5,
    animal_tag: "PE-40",
    animal_status: "ACTIVE",
    current_bucket: "PREGNANCY_EARLY",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2026-04-01T00:30:00Z",
    also_asked_by: [],
    pregnancy_notes: [],
    ...overrides,
  };
}

const dewormingRound: HealthRoundOut = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-04-01T00:30:00Z",
  required_components: ["Deworming"],
  total_targets: 2,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 2,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    target({ pregnancy_notes: [EARLY] }),
    target({ animal_id: 6, animal_tag: "OPEN-1", current_bucket: "FOUNDATION" }),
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
  server.use(http.get("/api/health/rounds/91", () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("a pregnant doe on a herd deworming round (health-fu-03)", () => {
  it("marks her row, and not the open doe's", async () => {
    renderPanel(dewormingRound);
    const mark = await screen.findByTestId("round-target-pregnancy-5-NO_BENZIMIDAZOLE");
    // health-07 (register H07-VALUES): the register's substitute, never a
    // bare "ask the vet".
    expect(mark).toHaveTextContent(
      "Pregnant (day 40): no albendazole for this doe. Give fenbendazole in its place, always "
        + "with the farm's second dewormer (closantel or levamisole); never fenbendazole alone.",
    );
    expect(mark).toHaveAttribute("data-tone", "warning");
    expect(screen.queryByTestId(/^round-target-pregnancy-6-/)).not.toBeInTheDocument();
  });

  it("marks it in Telugu", async () => {
    renderPanel(dewormingRound, "te");
    const mark = await screen.findByTestId("round-target-pregnancy-5-NO_BENZIMIDAZOLE");
    await waitFor(() =>
      expect(mark).toHaveTextContent(
        fill(te["health.review.pregnantNoBenzimidazole"] ?? "", { day: 40 }),
      ),
    );
    expect(mark.textContent).not.toContain("albendazole");
  });

  it("renders nothing for a round from a server without the marks", async () => {
    const bare: Partial<HealthRoundTargetOut> = target({});
    delete bare.pregnancy_notes;
    renderPanel({ ...dewormingRound, targets: [bare as HealthRoundTargetOut] });
    await screen.findByText("PE-40");
    expect(screen.queryByTestId(/^round-target-pregnancy-/)).not.toBeInTheDocument();
  });
});

const ET = "Enterotoxaemia (ET)";
const HS = "Haemorrhagic Septicaemia (HS)";

/** Q4's example: the 1 May ET + HS round, six days after a doe's second
 *  pre-kidding dose. */
const etHsRound: HealthRoundOut = {
  ...dewormingRound,
  required_components: [ET, HS],
  remaining_units: 4,
  targets: [
    target({ animal_id: 5, animal_tag: "Q4-DOE", current_bucket: "PREGNANCY_LATE" }),
    target({ animal_id: 6, animal_tag: "OPEN-1", current_bucket: "FOUNDATION" }),
  ],
};

describe("leaving an animal out of a round of two or more doses (health-fu-03 R1)", () => {
  it("says before Exclude that the exclusion covers every dose of the round", async () => {
    const user = userEvent.setup();
    renderPanel(etHsRound);
    await screen.findByText("Q4-DOE");
    expect(screen.queryByTestId("round-exclude-all-doses")).not.toBeInTheDocument();
    expect(screen.getByTestId("round-exclude")).not.toHaveAttribute("aria-describedby");
    await user.click(screen.getByTestId("round-target-5"));
    const hint = screen.getByTestId("round-exclude-all-doses");
    expect(hint).toHaveTextContent(
      `An exclusion covers every dose of this round (${programmeLabel(ET, "en")}, `
        + `${programmeLabel(HS, "en")}): none can be recorded for the selected animals afterwards. `
        + "Record the doses the vet still wants them to have first, then exclude them.",
    );
    expect(hint).toHaveAttribute("data-tone", "warning");
    // health-fu-05: Exclude is also described by the also-stops line (the doe
    // still lacks both ET and HS), so the round-wide note is one of its notes.
    expect((screen.getByTestId("round-exclude").getAttribute("aria-describedby") ?? "").split(" "))
      .toContain(hint.id);
    await user.click(screen.getByTestId("round-target-5"));
    expect(screen.queryByTestId("round-exclude-all-doses")).not.toBeInTheDocument();
  });

  it("says it in Telugu", async () => {
    const user = userEvent.setup();
    renderPanel(etHsRound, "te");
    await screen.findByText("Q4-DOE");
    await user.click(screen.getByTestId("round-target-5"));
    await waitFor(() =>
      expect(screen.getByTestId("round-exclude-all-doses")).toHaveTextContent(
        fill(te["health.round.excludeAllDoses"] ?? "", {
          components: `${programmeLabel(ET, "te")}, ${programmeLabel(HS, "te")}`,
        }),
      ),
    );
  });

  it("stays quiet on a round of one dose", async () => {
    const user = userEvent.setup();
    renderPanel(dewormingRound);
    await screen.findByText("PE-40");
    await user.click(screen.getByTestId("round-target-5"));
    expect(screen.getByTestId("round-target-5")).toBeChecked();
    expect(screen.queryByTestId("round-exclude-all-doses")).not.toBeInTheDocument();
  });
});

describe("pregnancyNoteText", () => {
  const t = (language: "en" | "te") =>
    (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
      translate(language, key, vars);

  it("words each mark in both languages", () => {
    const due = "2026-05-21";
    expect(pregnancyNoteText({ ...EARLY, kind: "LIVE_VACCINE", gestation_day: 95 }, t("en"), "en")).toBe(
      "Pregnant (day 95): ask the vet before this live vaccine.",
    );
    expect(pregnancyNoteText({ ...EARLY, kind: "PRE_KIDDING_ET", due_date: due }, t("en"), "en")).toBe(
      `Pregnant: her pre-kidding ET + TT is due on ${formatDate(due, "en")}. `
        + "Give one ET dose, record it once, and ask the vet which.",
    );
    expect(pregnancyNoteText({ ...EARLY, kind: "PRE_KIDDING_ET", due_date: due }, t("te"), "te")).toBe(
      fill(te["health.review.preKiddingEtOverlap"] ?? "", { date: formatDate(due, "te") }),
    );
    expect(pregnancyNoteText({ ...EARLY, kind: "LIVE_VACCINE", gestation_day: 95 }, t("te"), "te")).toBe(
      fill(te["health.review.pregnantLiveVaccine"] ?? "", { day: 95 }),
    );
  });

  it("says nothing it cannot fill, or for a kind it does not know", () => {
    expect(pregnancyNoteText({ ...EARLY, kind: "PRE_KIDDING_ET", due_date: null }, t("en"), "en")).toBeNull();
    expect(
      pregnancyNoteText({ ...EARLY, kind: "SOMETHING_NEW" as PregnancyNoteOut["kind"] }, t("en"), "en"),
    ).toBeNull();
  });
});
