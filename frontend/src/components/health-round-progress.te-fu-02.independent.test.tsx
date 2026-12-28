/**
 * te-fu-02 independent verification: the herd-round panel names the
 * Deworming programme in Telugu (D2) wherever it names a component, while
 * the value the panel hands the health form stays the seeded template name.
 *
 * Written by the cluster's independent tester from the spec. A deworming
 * round (the backend's template_names_for_task gives ("Deworming",)) is
 * rendered in Telugu and in English, and checked for:
 * - the component option, whose value must still be "Deworming": the health
 *   form stores it as disease_target and schedule_template_name, so a
 *   translated value would silently record a different programme;
 * - the coverage line, the earlier-dose line and both double-dose markers
 *   (another round, and the animal's own batch day-4 deworming duty);
 * - the quarantine add warning's dose list and the overlap line, when a
 *   batch-quarantine animal is picked for the deworming round.
 * The Telugu strings await the owner's native-speaker review.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut, RoundAskOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { TE_CORE_TERMS } from "@/lib/i18n/te-glossary";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const DEWORM = TE_CORE_TERMS.deworm.word;
const TASK_ID = 61;

/** Another open deworming round that still asks the animal (hfu-04): the
 *  June worm check since health-08-worm-checks. */
const otherRound: RoundAskOut = {
  task_id: 62,
  title_key: "deworming_round",
  title_args: { month: "June", year: 2027 },
  title:
    "Worm check (June 2027) — FAMACHA and Five Point Check, every goat from 1 month (list: 2 months+); one pooled dung sample per pen; deworm only by the rules: kid pens by the 3rd, all by the 5th",
  component: "Deworming",
  kind: "round",
};

/** The animal's own batch day-4 deworming duty (hfu-17). */
const batchDuty: RoundAskOut = {
  task_id: 701,
  title_key: "quarantine_deworm",
  title_args: { batch_id: 9, day: 4, due_date: "2027-01-04" },
  // quarantine-v2 re-baseline: the protocol v2's four-drug quarantine drench.
  title: "[Batch #9] Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel",
  component: "Deworming",
  kind: "batch",
  due_date: "2027-01-04",
  combined: false,
};

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 4,
    animal_tag: "HERD-1",
    animal_status: "ACTIVE",
    current_bucket: "FOUNDATION",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2027-01-01T00:30:00Z",
    also_asked_by: [],
    ...overrides,
  };
}

const dewormingRound: HealthRoundOut = {
  task_id: TASK_ID,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2027-01-01T00:30:00Z",
  required_components: ["Deworming"],
  total_targets: 3,
  excluded_targets: 0,
  covered_targets: 1,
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
    target({ animal_id: 4, animal_tag: "HERD-1", covered_components: ["Deworming"] }),
    target({ animal_id: 5, animal_tag: "HERD-2", earlier_dose_components: ["Deworming"], also_asked_by: [otherRound] }),
    target({ animal_id: 6, animal_tag: "B9-0001", current_bucket: "QUARANTINE", also_asked_by: [batchDuty] }),
  ],
};

const quarantineAnimals = [
  { id: 32, tag_number: "B7-0002", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
    restriction_version: 0, in_batch_quarantine: true },
];

function serve(body: HealthRoundOut) {
  server.use(
    http.get(`/api/health/rounds/${TASK_ID}`, () => HttpResponse.json(body)),
    http.get("/api/health/animals", () =>
      HttpResponse.json({ animals: quarantineAnimals, total: 1, limit: 50, offset: 0 })),
  );
}

function renderPanel(language: "en" | "te", onComponentChange = vi.fn()) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  serve(dewormingRound);
  renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={TASK_ID} component="" onComponentChange={onComponentChange}
        onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
  return onComponentChange;
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("the deworming round panel in Telugu (te-fu-02 D2)", () => {
  it("offers the Deworming component in Telugu but hands the form the template name", async () => {
    const onComponentChange = renderPanel("te");
    const select = await screen.findByLabelText(te["health.round.component"]!);
    const option = await within(select).findByRole("option", { name: DEWORM });
    expect(option).toHaveValue("Deworming");
    expect(within(select).queryByRole("option", { name: "Deworming" })).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.selectOptions(select, option);
    expect(onComponentChange).toHaveBeenCalledWith("Deworming", "Deworming");
    expect(onComponentChange).not.toHaveBeenCalledWith(DEWORM);
  });

  it("names the dose in Telugu on the coverage and earlier-dose lines", async () => {
    renderPanel("te");
    await screen.findByText("HERD-1");
    await waitFor(() =>
      expect(screen.getByText(`${te["health.round.coverage"]}: ${DEWORM}`)).toBeInTheDocument());
    expect(screen.getByTestId("round-target-earlier-5")).toHaveTextContent(
      te["health.round.coveredEarlier"]!.replace("{components}", DEWORM),
    );
    // No English programme name is left on the panel.
    const panel = screen.getByRole("region", { name: te["health.round.title"] });
    expect(panel.textContent ?? "").not.toMatch(/Deworming|deworm/i);
  });

  it("names the dose in Telugu in both double-dose markers", async () => {
    renderPanel("te");
    const other = await screen.findByTestId("round-target-also-asked-5");
    await waitFor(() => expect(other).toHaveTextContent(
      te["health.round.alsoAskedBy"]!
        .replace("{component}", DEWORM)
        .replace("{round}", resolveTaskTitle(otherRound, "te")),
    ));
    // health-08-worm-checks: the other round is a worm check; its title names
    // the drench with the glossary word.
    expect(resolveTaskTitle(otherRound, "te").startsWith("పురుగుల పరీక్ష (జూన్ 2027)")).toBe(true);
    expect(resolveTaskTitle(otherRound, "te")).toContain(DEWORM);
    const batch = screen.getByTestId("round-target-also-asked-6");
    expect(batch.textContent ?? "").toContain(`కూడా ${DEWORM} వేస్తుంది`);
    expect(batch.textContent ?? "").toContain(`రోజు 4: క్వారంటైన్ ${DEWORM}`);
    expect(batch.textContent ?? "").not.toMatch(/Deworming|deworm/i);
  });

  it("lists the batch schedule's doses and the overlap in Telugu when a quarantine animal is picked", async () => {
    renderPanel("te");
    const user = userEvent.setup();
    await screen.findByText("HERD-1");
    await user.click(screen.getByRole("button", { name: te["health.round.addAnimal"] }));
    await user.click(await screen.findByRole("option", { name: /B7-0002/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const warning = await screen.findByTestId("round-quarantine-add-warning");
    await waitFor(() => expect(warning).toHaveTextContent(
      `దాని బ్యాచ్ షెడ్యూల్‌లో ${DEWORM}, PPR, చిటుకు రోగం (ET) + ధనుర్వాతం, మేకల మశూచి (గోట్ పాక్స్), గాలికుంటు (FMD) వేస్తారు.`,
    ));
    expect(screen.getByTestId("round-quarantine-add-overlap")).toHaveTextContent(
      te["health.round.quarantineAddOverlap"]!.replace("{components}", DEWORM),
    );
    // The vet's box still guards the addition.
    expect(screen.getByTestId("round-add")).toBeDisabled();
  });
});

describe("the deworming round panel in English is unchanged", () => {
  it("offers, covers and marks the Deworming component in English", async () => {
    const onComponentChange = renderPanel("en");
    const select = await screen.findByLabelText(en["health.round.component"]);
    const option = await within(select).findByRole("option", { name: "Deworming" });
    expect(option).toHaveValue("Deworming");
    expect(screen.getByText(`${en["health.round.coverage"]}: Deworming`)).toBeInTheDocument();
    expect(screen.getByTestId("round-target-earlier-5")).toHaveTextContent("Covered by an earlier dose: Deworming");
    expect(screen.getByTestId("round-target-also-asked-5")).toHaveTextContent(
      `Also on “${otherRound.title}” for Deworming: give it once, record it in either round.`,
    );
    expect(screen.getByTestId("round-target-also-asked-6").textContent ?? "").toContain("also gives Deworming");
    const panel = screen.getByRole("region", { name: en["health.round.title"] });
    expect(panel.textContent ?? "").not.toMatch(/[ఀ-౿]/u);
    const user = userEvent.setup();
    await user.selectOptions(select, option);
    expect(onComponentChange).toHaveBeenCalledWith("Deworming", "Deworming");
  });
});
