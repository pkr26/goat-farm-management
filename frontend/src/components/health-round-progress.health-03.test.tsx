/**
 * health-03 remediation: the batch-quarantine note on a kids' booster round.
 *
 * A young-stock booster round asks for a booster from a week before its date
 * (its cohort's lead), also for a released arrival added by hand; a
 * whole-herd round counts the quarantine dose until the date itself. The
 * note shown on every round with batch animals in quarantine must say both,
 * and point to the later monthly booster round rather than promise that this
 * round gives the booster.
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
  it("tells the manager a booster round asks a week ahead and a later booster round follows up", async () => {
    renderPanel("en");
    const note = await screen.findByTestId("round-quarantine-note");
    const text = note.textContent ?? "";
    expect(text).toContain("2 animals still in purchase-batch quarantine");
    expect(text).toContain("a booster round asks for it from a week before that date");
    expect(text).toContain("Never give it earlier than a round asks for it");
    expect(text).toContain("a later monthly booster round will");
    // The old copy said the round asks nothing until the date itself, which a
    // booster round's one-week lead made untrue.
    expect(text).not.toContain("until that date the round counts the quarantine dose");
  });

  it("says the same to the crew in Telugu", async () => {
    renderPanel("te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() =>
      expect(note.textContent ?? "").toContain("బూస్టర్ టీకా రౌండ్ మాత్రం ఆ తేదీకి వారం ముందు నుంచే అడుగుతుంది"),
    );
    const text = note.textContent ?? "";
    expect(text).toContain("2 మేకలు");
    expect(text).toContain("రౌండ్ అడగక ముందు అస్సలు వేయకండి");
    expect(text).toContain("తర్వాతి నెలల్లో వచ్చే బూస్టర్ టీకా రౌండ్ అడుగుతుంది");
    expect(text).not.toContain("ఆ తేదీ వరకు రౌండ్ క్వారంటైన్ మోతాదునే");
    expect(te["health.round.quarantineNote"]).toContain("{count}");
  });
});
