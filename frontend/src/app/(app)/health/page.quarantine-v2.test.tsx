/**
 * quarantine-v2 round A (QV-F04 part): the health page's quarantine step
 * reviews and the seller's card.
 *
 * - A step's review lists who its list leaves out and why (not_listed): an
 *   age not yet reached, a full quarantine drench already given, a booster
 *   not yet due; hfu-17's 'already had' line keeps ALREADY_DOSED.
 * - The day-4 drench keeps and marks a goat drenched since arrival, with the
 *   product she had; each listed goat has a 'Not drinking: drench later'
 *   tick, which leaves her off the record (drench_later_ids).
 * - A quarantine ET + TT step takes a record of one of its two vaccines; the
 *   record names it and says the app lists the goats for the other.
 * - A booster step marks a dose of her course that came from another list.
 * - A seller's vaccine dose has the 'card seen' tick and the history-only
 *   note, on or before the purchase date.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  AlreadyDosedOut,
  BatchDutyNotListedOut,
  HealthBulkTargetPreviewOut,
  TaskOut,
} from "@/api/generated/models";
import { farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const TODAY = farmToday();
const EARLIER = "2027-03-02";

function step(id: number, key: string, day: number, english: string, category: TaskOut["category"]): TaskOut {
  return {
    id, title: `[Batch #9] ${english}`, title_key: key, title_args: { batch_id: 9, day, due_date: TODAY },
    due_date: TODAY, status: "PENDING", category, auto_generated: true, animal_id: null,
    purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2027-03-01T00:00:00Z", created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=9`,
  };
}

const drench = step(
  490, "quarantine_deworm", 4,
  "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel",
  "DEWORMING",
);
const etDose1 = step(
  491, "quarantine_et_dose1", 4,
  "Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling as the drench",
  "VACCINE",
);
const fmdBooster = step(
  492, "quarantine_fmd_booster", 39,
  "Day 39: FMD booster, 1 ml deep in the neck muscle, for the goats listed (their first dose is 21 or more days old)",
  "VACCINE",
);
const STEPS = [drench, etDose1, fmdBooster];

const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
  { id: 7, tag_number: "B9-0003", name: null },
];

function preview(
  taskId: number,
  ids: number[],
  extra: { already_dosed?: AlreadyDosedOut[]; not_listed?: BatchDutyNotListedOut[] } = {},
): HealthBulkTargetPreviewOut {
  return {
    scope: "batch", bucket: null, purchase_batch_id: 9, task_id: taskId, round_component: null,
    target_animal_ids: ids,
    target_animals: ANIMALS.filter((animal) => ids.includes(animal.id)),
    target_animal_ages_months: ids.map(() => 10),
    target_count: ids.length, max_targets: 250, has_more: false, matching_count: null,
    target_animal_also_asked_by: [],
    already_dosed: extra.already_dosed ?? [],
    not_listed: extra.not_listed ?? [],
  };
}

let review: HealthBulkTargetPreviewOut;
let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 3, tag_number: "G-003", name: null, current_bucket: "QUARANTINE", purchase_date: "2026-11-10" }],
      total: 1, limit: 50, offset: 0,
    })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 3 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: STEPS, overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json(STEPS.find((task) => String(task.id) === params.taskId))),
    http.get("/api/health/events/et-repeat-check", () => HttpResponse.json({ gives_et: false, recent_et_doses: [] })),
    http.get("/api/health/events/drench-gap-check", () => HttpResponse.json({ applies: false, drench_vaccine_gaps: [] })),
    http.post("/api/health/events/preview", () => HttpResponse.json(review)),
    http.post("/api/health/events", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json([], { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openDialog(language: "en" | "te") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await screen.findByText(translate(language, "health.log.title"));
  await user.click(await screen.findByRole("button", { name: translate(language, "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  return { user, dialog };
}

async function linkStep(language: "en" | "te", task: TaskOut) {
  const { user, dialog } = await openDialog(language);
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
  return { user, dialog };
}

async function reviewStep(language: "en" | "te", task: TaskOut) {
  const { user, dialog } = await linkStep(language, task);
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
  return { user, dialog };
}

describe("a quarantine step's review (quarantine-v2)", () => {
  it("says who the drench leaves out and marks an earlier drench, with a not-drinking tick per goat", async () => {
    review = preview(drench.id, [5, 6], {
      already_dosed: [
        { animal_id: 5, animal_tag: "B9-0001", component: "Deworming", date: EARLIER, left_out: false, product_name: "Ivermectin" },
      ],
      not_listed: [
        { animal_id: 7, animal_tag: "B9-0003", reason: "FULL_COMBINATION", component: "Deworming", date: EARLIER },
      ],
    });
    const { dialog } = await reviewStep("en", drench);
    const left = await within(dialog).findByTestId("reviewed-not-listed-7");
    expect(left).toHaveTextContent(
      `B9-0003: already had the full quarantine drench on ${formatDate(EARLIER, "en")}; not dosed again`,
    );
    expect(left).toHaveAttribute("data-reason", "FULL_COMBINATION");
    expect(within(dialog).getByTestId("reviewed-already-dosed-5")).toHaveTextContent(
      `B9-0001 had Ivermectin on ${formatDate(EARLIER, "en")} since arrival; she stays on the list for the full quarantine drench`,
    );
    for (const id of [5, 6]) {
      expect(within(dialog).getByTestId(`reviewed-drench-later-${id}`)).not.toBeChecked();
    }
    expect(within(dialog).queryByTestId("reviewed-drench-later-7")).not.toBeInTheDocument();
  });

  it("says the drench rows in Telugu", async () => {
    review = preview(drench.id, [5, 6], {
      not_listed: [
        { animal_id: 7, animal_tag: "B9-0003", reason: "BELOW_DRENCH_AGE", component: "Deworming", date: EARLIER },
      ],
    });
    const { dialog } = await reviewStep("te", drench);
    const left = await within(dialog).findByTestId("reviewed-not-listed-7");
    expect(left).toHaveTextContent("2 నెలల లోపు వయసు");
    expect(left.textContent).not.toMatch(/under 2 months|\{\w+\}/);
    expect(within(dialog).getByTestId("reviewed-drench-later-5").closest("label")).toHaveTextContent(
      "నీళ్లు తాగడం లేదు: నులిపురుగుల మందు తర్వాత",
    );
  });

  it("leaves a goat ticked 'not drinking' off the record and names her for tomorrow's catch-up", async () => {
    review = preview(drench.id, [5, 6]);
    const { user, dialog } = await reviewStep("en", drench);
    await user.click(await within(dialog).findByTestId("reviewed-drench-later-6"));
    expect(within(dialog).getByTestId("reviewed-drench-later-6")).toBeChecked();
    const confirm = within(dialog).getByRole("button", { name: /^Confirm for 2 animals/ });
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: drench.id, expected_animal_ids: [5], drench_later_ids: [6] });
  });

  it("marks a booster step's dose from another list and says why a goat is not listed", async () => {
    review = preview(fmdBooster.id, [5], {
      already_dosed: [{ animal_id: 5, animal_tag: "B9-0001", component: "FMD", date: EARLIER, left_out: false }],
      not_listed: [
        { animal_id: 6, animal_tag: "B9-0002", reason: "BOOSTER_NOT_DUE", component: "FMD", date: "2027-04-20" },
        { animal_id: 7, animal_tag: "B9-0003", reason: "BOOSTER_NOT_DUE", component: "FMD", date: null },
      ],
    });
    const { dialog } = await reviewStep("en", fmdBooster);
    expect(await within(dialog).findByTestId("reviewed-already-dosed-5")).toHaveTextContent(
      `B9-0001's FMD dose on ${formatDate(EARLIER, "en")} came from another list; this is her booster`,
    );
    expect(within(dialog).getByTestId("reviewed-not-listed-6")).toHaveTextContent(
      `B9-0002: FMD booster not due until ${formatDate("2027-04-20", "en")}`,
    );
    expect(within(dialog).getByTestId("reviewed-not-listed-7")).toHaveTextContent(
      "B9-0003: no first FMD dose yet, so no booster",
    );
    expect(within(dialog).queryByTestId("reviewed-drench-later-5")).not.toBeInTheDocument();
  });
});

describe("a one-vaccine record on a quarantine ET + TT step (quarantine-v2, H06-PARTIAL)", () => {
  it("records the one vaccine ticked, by name, and says the other follows tomorrow", async () => {
    review = preview(etDose1.id, [5, 6]);
    const { user, dialog } = await linkStep("en", etDose1);
    const hint = await within(dialog).findByText(translate("en", "health.form.componentsPartialHint"));
    expect(hint).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("health-component-tetanus-tt"));
    expect(within(dialog).getByTestId("health-component-tetanus-tt")).not.toBeChecked();
    expect(within(dialog).getByTestId("health-component-enterotoxaemia-et")).toBeChecked();
    expect(within(dialog).queryByTestId("health-components-required")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: translate("en", "health.form.reviewTargets") }));
    const confirm = await within(dialog).findByRole("button", { name: /^Confirm for 2 animals/ });
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      task_id: etDose1.id,
      schedule_components: ["Enterotoxaemia (ET)"],
      disease_target: "Enterotoxaemia (ET)",
    });
  });

  it("asks for at least one of the two", async () => {
    review = preview(etDose1.id, [5, 6]);
    const { user, dialog } = await linkStep("en", etDose1);
    await user.click(await within(dialog).findByTestId("health-component-tetanus-tt"));
    await user.click(within(dialog).getByTestId("health-component-enterotoxaemia-et"));
    expect(await within(dialog).findByTestId("health-components-required")).toHaveTextContent(
      translate("en", "health.validation.componentsOne"),
    );
  });
});
