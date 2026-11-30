/**
 * health-03 remediation: the batch-quarantine note on a kids' booster round.
 *
 * A young-stock booster round asks for a booster from a week before its date
 * (its cohort's lead); a whole-herd round counts the quarantine dose until
 * the date itself. The note must point to a later round rather than promise
 * that this round gives the booster.
 *
 * hfu-02 re-baseline: the booster detail moved to the docs, and a batch's
 * release leaves young-stock rounds alone (quarantine_joins_on_release is
 * false), so a booster round's note says a later round lists the batch when
 * a dose is due, never that this round takes it.
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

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

const boosterRound = {
  task_id: 77,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2025-12-01T00:30:00Z",
  required_components: ["FMD"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 2,
  quarantine_joins_on_release: false,
  limit: 50,
  offset: 0,
  targets: [
    {
      animal_id: 5,
      animal_tag: "KID-BOOST",
      animal_status: "ACTIVE",
      current_bucket: "MALE_KIDS",
      covered_components: [],
      earlier_dose_components: [],
      exclusion_reason: null,
      excluded_by_id: null,
      excluded_at: null,
      inclusion_reason: null,
      added_at: "2025-12-01T00:30:00Z",
    },
  ],
};

function renderPanel(language: "en" | "te") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/health/rounds/77", () => HttpResponse.json(boosterRound)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={77} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("HealthRoundProgress quarantine note (health-03)", () => {
  it("tells the manager a later round lists the batch, never that this booster round takes it", async () => {
    renderPanel("en");
    const note = await screen.findByTestId("round-quarantine-note");
    const text = note.textContent ?? "";
    expect(text).toContain("2 animals in purchase-batch quarantine are not on this list");
    expect(text).toContain("after release a later round lists them when a dose is due");
    expect(text).not.toContain("automatically");
    // The old copy said the round asks nothing until the date itself, which a
    // booster round's one-week lead made untrue.
    expect(text).not.toContain("until that date the round counts the quarantine dose");
  });

  it("says the same to the crew in Telugu", async () => {
    renderPanel("te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() =>
      expect(note.textContent ?? "").toContain("తర్వాతి రౌండ్ లిస్టులో అవి వస్తాయి"),
    );
    const text = note.textContent ?? "";
    expect(text).toContain("2 మేకలు");
    expect(text).not.toContain("ఆటోమేటిక్‌గా");
    expect(text).not.toContain("ఆ తేదీ వరకు రౌండ్ క్వారంటైన్ మోతాదునే");
    expect(te["health.round.quarantineNoteLater"]).toContain("{count}");
  });
});
