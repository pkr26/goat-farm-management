/**
 * hfu-17 independent verification: the round panel names a quarantine
 * animal's batch duty, says which of the round's vaccines the batch schedule
 * gives, and links the warning and the "Left the herd" line to their controls.
 *
 * Aimed past the implementer's cases: a row asked by another round AND its
 * batch duty, a deworming round and a four-vaccine round's overlap line (in
 * the round's order, never CCPP or HS), a non-quarantine pick (no warning, no
 * description), the description surviving a server refusal, and the Telugu
 * combined marker never telling the crew to "give it once".
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut, RoundAskOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { QUARANTINE_ROUND_ADDITION_DETAIL } from "@/lib/server-error-phrases";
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

const otherRound: RoundAskOut = {
  task_id: 93,
  title_key: null,
  title_args: {},
  title: "Goat Pox round (2024)",
  component: "Goat Pox",
  kind: "round",
  due_date: null,
  combined: false,
};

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

function row(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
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
    inclusion_reason: "Vet ordered it: outbreak in the village",
    added_at: "2025-05-03T00:30:00Z",
    also_asked_by: [],
    ...overrides,
  };
}

function round(overrides: Partial<HealthRoundOut>): HealthRoundOut {
  return {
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
    quarantine_animals: 1,
    quarantine_joins_on_release: true,
    young_stock_animals: 0,
    young_stock_gap_components: [],
    young_stock_min_age_months: 3,
    limit: 50,
    offset: 0,
    targets: [
      row({}),
      row({ animal_id: 6, animal_tag: "HERD-1", current_bucket: "FOUNDATION", inclusion_reason: null }),
    ],
    ...overrides,
  };
}

const animals = [
  { id: 32, tag_number: "B7-0002", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
    restriction_version: 0, in_batch_quarantine: true },
  { id: 31, tag_number: "NEW-31", name: null, current_bucket: "FOUNDATION", movement_restricted: false,
    restriction_version: 0, in_batch_quarantine: false },
];

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(body: HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(
    http.get("/api/health/rounds/91", () => HttpResponse.json(body)),
    http.get("/api/health/animals", () => HttpResponse.json({ animals, total: 2, limit: 50, offset: 0 })),
  );
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

async function pick(user: ReturnType<typeof userEvent.setup>, label: string, option: RegExp) {
  await user.click(screen.getByRole("button", { name: label }));
  await user.click(await screen.findByRole("option", { name: option }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("a row asked by another round and by its batch duty (hfu-17)", () => {
  it("names both, each with its own instruction", async () => {
    renderPanel(round({ targets: [row({ also_asked_by: [otherRound, goatPoxDuty] })] }));
    const marker = await screen.findByTestId("round-target-also-asked-5");
    const lines = within(marker).getAllByText(/./, { selector: "p" });
    expect(lines.map((line) => line.textContent)).toEqual([
      `Also on “${resolveTaskTitle(otherRound, "en")}” for Goat Pox: give it once, record it in either round.`,
      `Its batch's duty “${resolveTaskTitle(goatPoxDuty, "en")}” (due ${formatDate("2025-05-30", "en")}) `
        + "also gives Goat Pox: give it once. A dose recorded here leaves this animal out of that duty.",
    ]);
  });

  it("never tells the Telugu crew to give a combined ET + Tetanus duty's ET once here", async () => {
    renderPanel(round({
      required_components: [ET, HS],
      targets: [row({ also_asked_by: [etTetanusDuty] })],
    }), "te");
    const marker = await screen.findByTestId("round-target-also-asked-5");
    await waitFor(() =>
      expect(marker).toHaveTextContent(
        fill(te["health.round.alsoAskedByBatchCombined"] ?? "", {
          duty: resolveTaskTitle(etTetanusDuty, "te"),
          date: formatDate("2025-05-20", "te"),
          component: te["taskGen.programme.et"] ?? "",
        }),
      ),
    );
    expect(marker.textContent).not.toContain("ఒక్కసారే వేయండి");
    expect(marker.textContent).toContain("ధనుర్వాతం");
    expect(marker.textContent).not.toMatch(/Its batch|Tetanus|ask the vet/);
  });
});

describe("the quarantine add warning's overlap line (hfu-17)", () => {
  it("lists the round's protocol vaccines in the round's order, never CCPP", async () => {
    const body = round({ required_components: ["FMD", "CCPP", "PPR", "Goat Pox"] });
    const user = userEvent.setup();
    renderPanel(body);
    await screen.findByText("HERD-1");
    await pick(user, "Animal to add", /B7-0002/);
    const overlap = await screen.findByTestId("round-quarantine-add-overlap");
    expect(overlap).toHaveTextContent("This round asks FMD, PPR, Goat Pox, which its batch schedule also gives.");
    expect(overlap).toHaveAttribute("id", "round-quarantine-add-overlap-91");
    expect(overlap.textContent).not.toContain("CCPP");
  });

  it("names deworming for a deworming round", async () => {
    const body = round({ required_components: ["Deworming"] });
    const user = userEvent.setup();
    renderPanel(body);
    await screen.findByText("HERD-1");
    await pick(user, "Animal to add", /B7-0002/);
    expect(await screen.findByTestId("round-quarantine-add-overlap")).toHaveTextContent(
      fill(en["health.round.quarantineAddOverlap"], { components: "Deworming" }),
    );
  });

  it("shows no warning, no overlap and no description for an animal outside batch quarantine", async () => {
    const user = userEvent.setup();
    renderPanel(round({}));
    await screen.findByText("HERD-1");
    await pick(user, "Animal to add", /NEW-31/);
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "Bought last week");
    expect(screen.queryByTestId("round-quarantine-add-warning")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-quarantine-add-overlap")).not.toBeInTheDocument();
    const add = screen.getByRole("button", { name: "Add an animal to this round" });
    expect(add).toBeEnabled();
    expect(add).not.toHaveAttribute("aria-describedby");
  });

  it("describes the box and the gated Add after a server refusal, with every id resolving", async () => {
    server.use(http.post("/api/health/rounds/91/targets", () => HttpResponse.json(
      { detail: QUARANTINE_ROUND_ADDITION_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 })));
    const user = userEvent.setup();
    renderPanel(round({ required_components: [ET, HS] }));
    await screen.findByText("HERD-1");
    // The picker did not know: the server's refusal shows the warning.
    await pick(user, "Animal to add", /NEW-31/);
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "Vet ordered HS");
    await user.click(screen.getByRole("button", { name: "Add an animal to this round" }));
    await screen.findByRole("alert");
    const box = await screen.findByRole("checkbox", { name: "The vet ordered this dose during quarantine" });
    const add = screen.getByRole("button", { name: "Add an animal to this round" });
    expect(add).toBeDisabled();
    for (const control of [box, add]) {
      const ids = (control.getAttribute("aria-describedby") ?? "").split(" ").filter(Boolean);
      expect(ids.length).toBeGreaterThan(0);
      for (const id of ids) expect(document.getElementById(id), id).not.toBeNull();
      expect(control).toHaveAccessibleDescription(expect.stringContaining("NEW-31 is in purchase-batch quarantine."));
      expect(control).toHaveAccessibleDescription(
        expect.stringContaining("This round asks Enterotoxaemia (ET), which its batch schedule also gives."),
      );
    }
  });

  it("says the overlap in Telugu as the box's description", async () => {
    const user = userEvent.setup();
    renderPanel(round({ required_components: ["Goat Pox", "FMD"] }), "te");
    await screen.findByText("HERD-1");
    await pick(user, te["health.round.addAnimal"] ?? "", /B7-0002/);
    const expected = fill(te["health.round.quarantineAddOverlap"] ?? "", {
      components: `${te["taskGen.programme.goat_pox"] ?? ""}, ${te["taskGen.programme.fmd"] ?? ""}`,
    });
    const box = await screen.findByRole("checkbox", { name: te["health.round.quarantineAddConfirm"] ?? "" });
    await waitFor(() => expect(box).toHaveAccessibleDescription(expect.stringContaining(expected)));
    expect(screen.getByTestId("round-quarantine-add-overlap").textContent).not.toMatch(/This round asks/);
  });
});

describe("a departed row's checkbox (hfu-17 R2)", () => {
  it("is described by its own 'Left the herd' line when two panels are on one page", async () => {
    const sold = row({ animal_id: 8, animal_tag: "B9-0003", animal_status: "SOLD", inclusion_reason: null });
    server.use(
      http.get("/api/health/rounds/91", () => HttpResponse.json(round({ targets: [sold] }))),
      http.get("/api/health/rounds/92", () => HttpResponse.json(round({
        task_id: 92,
        targets: [{ ...sold, animal_status: "DEAD" }],
      }))),
    );
    renderWithProviders(
      <LanguageProvider>
        <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
        <HealthRoundProgress taskId={92} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
      </LanguageProvider>,
    );
    await waitFor(() => expect(screen.getAllByTestId("round-target-8")).toHaveLength(2));
    const [first, second] = screen.getAllByTestId("round-target-8");
    expect(first).toHaveAccessibleDescription("Left the herd: Sold");
    expect(second).toHaveAccessibleDescription("Left the herd: Dead");
  });
});
