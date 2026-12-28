/**
 * hfu-17: the round panel names a quarantine animal's own batch duty.
 *
 * B9-0001 (batch 9, in quarantine) is added to the open Goat Pox round on the
 * vet's order during a village outbreak. Its batch's day-30 Goat Pox duty
 * still lists it, so the row now says so (an `also_asked_by` entry of kind
 * "batch"): give it once; a dose recorded here leaves it out of that duty.
 * The day-20 ET + Tetanus duty gives ET together with tetanus, so its marker
 * says to ask the vet first.
 *
 * Riders: the add warning is the accessible description of its checkbox and
 * of the gated Add button (R1), and a departed animal's "Left the herd" line
 * is its checkbox's description (R2). The add control also says which of the
 * round's vaccines the batch schedule gives.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut, RoundAskOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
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

const goatPoxDuty: RoundAskOut = {
  task_id: 501,
  title_key: "quarantine_goat_pox_vaccine",
  title_args: { batch_id: 9, day: 30, due_date: "2025-05-30" },
  // quarantine-v2 re-baseline: the protocol v2 gives goat pox on day 11.
  title: "[Batch #9] Day 11: Goat Pox vaccine (live), 1 ml under the skin on the other side of the neck, for the goats listed: males and females under 3 months",
  component: "Goat Pox",
  kind: "batch",
  due_date: "2025-05-30",
  combined: false,
};

const etTetanusDuty: RoundAskOut = {
  task_id: 499,
  // quarantine-v2 re-baseline: the day-20 ET + Tetanus duty is the day-4
  // ET + TT dose 1.
  title_key: "quarantine_et_dose1",
  title_args: { batch_id: 9, day: 20, due_date: "2025-05-20" },
  title: "[Batch #9] Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling as the drench",
  component: ET,
  kind: "batch",
  due_date: "2025-05-20",
  combined: true,
};

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 5,
    animal_tag: "B9-0001",
    animal_status: "ACTIVE",
    current_bucket: "QUARANTINE",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: "Vet ordered Goat Pox now: outbreak in the village",
    added_at: "2025-05-03T00:30:00Z",
    also_asked_by: [],
    ...overrides,
  };
}

const goatPoxRound: HealthRoundOut = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2025-05-01T00:30:00Z",
  required_components: ["Goat Pox"],
  total_targets: 2,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 2,
  available_additions: 0,
  quarantine_animals: 2,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: 3,
  limit: 50,
  offset: 0,
  targets: [
    target({ also_asked_by: [goatPoxDuty] }),
    target({ animal_id: 6, animal_tag: "HERD-1", current_bucket: "FOUNDATION", inclusion_reason: null }),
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

describe("the batch duty marker on a quarantine animal's row (hfu-17)", () => {
  it("names the batch duty, its due date and the vaccine, and says the dose here leaves it out", async () => {
    renderPanel(goatPoxRound);
    const marker = await screen.findByTestId("round-target-also-asked-5");
    expect(marker).toHaveTextContent(
      `Its batch's duty “${resolveTaskTitle(goatPoxDuty, "en")}” (due ${formatDate("2025-05-30", "en")}) `
        + "also gives Goat Pox: give it once. A dose recorded here leaves this animal out of that duty.",
    );
    expect(marker).toHaveTextContent("[Batch #9] Day 11");
    expect(marker).toHaveAttribute("data-tone", "warning");
    expect(marker.textContent).not.toContain("record it in either round");
    expect(screen.queryByTestId("round-target-also-asked-6")).not.toBeInTheDocument();
  });

  it("says it in Telugu with the duty's Telugu title, date and vaccine name", async () => {
    renderPanel(goatPoxRound, "te");
    const marker = await screen.findByTestId("round-target-also-asked-5");
    await waitFor(() =>
      expect(marker).toHaveTextContent(
        fill(te["health.round.alsoAskedByBatch"] ?? "", {
          duty: resolveTaskTitle(goatPoxDuty, "te"),
          date: formatDate("2025-05-30", "te"),
          component: te["taskGen.programme.goat_pox"] ?? "",
        }),
      ),
    );
    expect(marker.textContent).toContain("ఒక్కసారే వేయండి");
    expect(marker.textContent).not.toContain("Its batch");
  });

  it("tells the crew to ask the vet when the batch duty gives ET with tetanus, in both languages", async () => {
    const etHs: HealthRoundOut = {
      ...goatPoxRound,
      required_components: [ET, HS],
      targets: [target({ also_asked_by: [etTetanusDuty] })],
    };
    const { unmount } = renderPanel(etHs);
    const marker = await screen.findByTestId("round-target-also-asked-5");
    expect(marker).toHaveTextContent(
      `Its batch's duty “${resolveTaskTitle(etTetanusDuty, "en")}” (due ${formatDate("2025-05-20", "en")}) `
        + "gives Enterotoxaemia (ET) together with Tetanus: ask the vet before giving Enterotoxaemia (ET) here.",
    );
    expect(marker.textContent).not.toContain("give it once");
    unmount();
    renderPanel(etHs, "te");
    const teMarker = await screen.findByTestId("round-target-also-asked-5");
    await waitFor(() =>
      expect(teMarker).toHaveTextContent(
        fill(te["health.round.alsoAskedByBatchCombined"] ?? "", {
          duty: resolveTaskTitle(etTetanusDuty, "te"),
          date: formatDate("2025-05-20", "te"),
          component: te["taskGen.programme.et"] ?? "",
        }),
      ),
    );
    expect(teMarker.textContent).toContain("పశువైద్యుడిని అడగండి");
  });

  it("keeps the other-round marker for an ask without a kind (an older server)", async () => {
    const herdAsk: RoundAskOut = {
      task_id: 93,
      title_key: "goat_pox_round",
      title_args: { year: 2024 },
      title: "Goat Pox round (2024)",
      component: "Goat Pox",
    };
    renderPanel({ ...goatPoxRound, targets: [target({ also_asked_by: [herdAsk] })] });
    const marker = await screen.findByTestId("round-target-also-asked-5");
    expect(marker).toHaveTextContent(
      `Also on “${resolveTaskTitle(herdAsk, "en")}” for Goat Pox: give it once, record it in either round.`,
    );
  });
});

describe("the add control's warning (hfu-17 R1)", () => {
  const animals = [
    { id: 32, tag_number: "B7-0002", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
      restriction_version: 0, in_batch_quarantine: true },
    { id: 31, tag_number: "NEW-31", name: null, current_bucket: "FOUNDATION", movement_restricted: false,
      restriction_version: 0, in_batch_quarantine: false },
  ];

  function withAnimals(body: HealthRoundOut) {
    server.use(
      http.get("/api/health/rounds/91", () => HttpResponse.json(body)),
      http.get("/api/health/animals", () => HttpResponse.json({ animals, total: 2, limit: 50, offset: 0 })),
    );
  }

  async function pick(user: ReturnType<typeof userEvent.setup>, label: string, option: RegExp) {
    await user.click(screen.getByRole("button", { name: label }));
    await user.click(await screen.findByRole("option", { name: option }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }

  it("is the description of the vet's-order box and of Add while Add waits for it", async () => {
    withAnimals(goatPoxRound);
    const user = userEvent.setup();
    renderPanel(goatPoxRound);
    await screen.findByText("HERD-1");
    await pick(user, "Animal to add", /B7-0002/);
    const warning = await screen.findByTestId("round-quarantine-add-warning");
    expect(warning).toHaveAttribute("id", "round-quarantine-add-warning-91");
    const box = screen.getByRole("checkbox", { name: "The vet ordered this dose during quarantine" });
    expect(box).toHaveAccessibleDescription(expect.stringContaining("B7-0002 is in purchase-batch quarantine."));
    expect(box).toHaveAccessibleDescription(
      expect.stringContaining("This round asks Goat Pox, which its batch schedule also gives."),
    );
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "Village outbreak");
    const add = screen.getByRole("button", { name: "Add an animal to this round" });
    expect(add).toBeDisabled();
    expect(add).toHaveAccessibleDescription(expect.stringContaining("Add it now only if the vet orders"));
    await user.click(box);
    expect(add).toBeEnabled();
    expect(add).not.toHaveAccessibleDescription(expect.stringContaining("purchase-batch quarantine"));
  });

  it("names the round's vaccines the batch schedule gives, in Telugu, and none for a CCPP round", async () => {
    const etHs = { ...goatPoxRound, required_components: [ET, HS] };
    withAnimals(etHs);
    const user = userEvent.setup();
    const { unmount } = renderPanel(etHs, "te");
    await screen.findByText("HERD-1");
    await pick(user, te["health.round.addAnimal"] ?? "", /B7-0002/);
    const overlap = await screen.findByTestId("round-quarantine-add-overlap");
    await waitFor(() =>
      expect(overlap).toHaveTextContent(
        fill(te["health.round.quarantineAddOverlap"] ?? "", { components: te["taskGen.programme.et"] ?? "" }),
      ),
    );
    expect(overlap.textContent).not.toContain(te["taskGen.programme.hs"] ?? "HS");
    unmount();
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);

    const ccpp = { ...goatPoxRound, required_components: ["CCPP"] };
    withAnimals(ccpp);
    renderPanel(ccpp);
    await screen.findByText("HERD-1");
    await pick(user, "Animal to add", /B7-0002/);
    expect(await screen.findByTestId("round-quarantine-add-warning")).toBeInTheDocument();
    expect(screen.queryByTestId("round-quarantine-add-overlap")).not.toBeInTheDocument();
    expect(en["health.round.quarantineAddOverlap"]).toBe(
      "This round asks {components}, which its batch schedule also gives.",
    );
  });
});

describe("a departed animal's row (hfu-17 R2)", () => {
  const departed: HealthRoundOut = {
    ...goatPoxRound,
    targets: [
      target({ animal_id: 7, animal_tag: "KID-DEAD", animal_status: "DEAD", current_bucket: "FEMALE_KIDS",
        inclusion_reason: null }),
      target({ animal_id: 6, animal_tag: "HERD-1", current_bucket: "FOUNDATION", inclusion_reason: null }),
    ],
  };

  it("describes the row's checkbox with the 'Left the herd' line, in English and Telugu", async () => {
    const { unmount } = renderPanel(departed);
    const box = await screen.findByTestId("round-target-7");
    expect(box).toHaveAccessibleName("Select KID-DEAD for exclusion");
    expect(box).toHaveAccessibleDescription("Left the herd: Dead");
    expect(screen.getByTestId("round-target-6")).toHaveAccessibleDescription("");
    unmount();
    renderPanel(departed, "te");
    const teBox = await screen.findByTestId("round-target-7");
    const line = screen.getByTestId("round-target-left-7");
    await waitFor(() => expect(line.textContent).toContain("మంద నుండి వెళ్లిపోయింది"));
    expect(teBox).toHaveAccessibleDescription(line.textContent ?? "");
  });
});
