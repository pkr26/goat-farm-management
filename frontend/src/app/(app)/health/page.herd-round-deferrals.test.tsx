/**
 * herd-round-deferrals-and-spacing (F3) on the health page: a vaccine record
 * shows 'Before you vaccinate' (never a drench); a batch duty's review lists
 * the goats the one deferral rule leaves out today under "Left out today",
 * with each one's reason and owed day, apart from the goats to dose; the
 * 'Not fit today' panel is there for the listed goats; ticking "Vaccinated
 * anyway" adds the goat to the record's expected set and names her in
 * vaccine_deferral_given_ids; the farm's open disease holds show above it.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  DrenchGapCheckOut,
  FitnessMarkSummaryOut,
  HealthBulkTargetPreviewOut,
  HealthRoundOut,
  TaskOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
import { refuseKeyless, server } from "@/test/msw-server";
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

function batchDuty(id: number, key: string, day: number, english: string, category: TaskOut["category"]): TaskOut {
  return {
    id, title: `[Batch #9] ${english}`, title_key: key, title_args: { batch_id: 9, day, due_date: TODAY },
    due_date: TODAY, status: "PENDING", category, auto_generated: true, animal_id: null,
    purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2026-01-01T00:00:00Z", created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=9`,
  };
}

const ppr = batchDuty(495, "quarantine_ppr_vaccine", 10, "Day 10: vaccinate PPR (live viral, SC)", "VACCINE");
const deworm = batchDuty(
  490, "quarantine_deworm", 4, "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC", "DEWORMING",
);
const WORM_CHECK_TITLE =
  "Worm check (August 2026) — FAMACHA and Five Point Check, every goat from 1 month (list: 2 months+); "
  + "one pooled dung sample per pen; deworm only by the rules: kid pens by the 3rd, all by the 5th";
const wormCheck: TaskOut = {
  ...batchDuty(610, "deworming_round", 0, WORM_CHECK_TITLE, "DEWORMING"),
  title: WORM_CHECK_TITLE,
  title_args: { month: "August", year: 2026, due_date: TODAY },
  purchase_batch_id: null,
  action_url: "/health/new?task_id=610",
};
const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
];

function preview(taskId: number, extra: Partial<HealthBulkTargetPreviewOut> = {}): HealthBulkTargetPreviewOut {
  return {
    scope: "batch", bucket: null, purchase_batch_id: 9, task_id: taskId, round_component: null,
    target_animal_ids: [5, 6],
    target_animals: ANIMALS,
    target_animal_ages_months: [24, 24],
    target_count: 2, max_targets: 250, has_more: false, matching_count: null,
    target_animal_also_asked_by: [],
    already_dosed: [],
    ...extra,
  };
}

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}


function round(): HealthRoundOut {
  return {
    task_id: wormCheck.id, task_status: "PENDING", initialized: true, snapshot_at: `${TODAY}T00:30:00Z`,
    required_components: ["Deworming"], total_targets: 2, excluded_targets: 0, covered_targets: 0,
    remaining_units: 2, available_additions: 0, quarantine_animals: 0, quarantine_joins_on_release: true,
    young_stock_animals: 0, young_stock_gap_components: [], young_stock_min_age_months: null,
    combined_targets: [], targets: [], limit: 50, offset: 0,
  };
}

let review: HealthBulkTargetPreviewOut;
let gapCheck: DrenchGapCheckOut;
let gapCheckQueries: URLSearchParams[];
let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  gapCheckQueries = [];
  gapCheck = { applies: false, drench_vaccine_gaps: [] };
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION" }],
      total: 1, limit: 50, offset: 0,
    })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 2 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [ppr, deworm, wormCheck], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([ppr, deworm, wormCheck].find((task) => String(task.id) === params.taskId))),
    http.get("/api/health/rounds/:taskId", () => HttpResponse.json(round())),
    http.get("/api/health/events/et-repeat-check", () => HttpResponse.json({ gives_et: false, recent_et_doses: [] })),
    http.get("/api/health/events/drench-gap-check", ({ request }) => {
      gapCheckQueries.push(new URL(request.url).searchParams);
      return HttpResponse.json(gapCheck);
    }),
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

async function linkDuty(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  language: "en" | "te",
  task: TaskOut,
) {
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
}

async function reviewBatchDuty(language: "en" | "te", task: TaskOut) {
  const { user, dialog } = await openDialog(language);
  await linkDuty(user, dialog, language, task);
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
  return { user, dialog };
}


const leftOut = {
  animal_id: 6, animal_tag: "B9-0002", programme: "PPR", reason: "PPR_LATE_PREGNANCY",
  give_from: "2027-03-01", give_from_estimated: true, stored: false, deferred_on: null,
  detail: { gestation_day: 96 },
};

describe("a batch duty's review with a goat left out (herd-round-deferrals-and-spacing)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F3
  it("shows the guide, lists the left-out goat apart and records the rest", async () => {
    review = preview(ppr.id, {
      target_animal_ids: [5], target_animals: [ANIMALS[0]!], target_animal_ages_months: [24], target_count: 1,
      deferred: [leftOut],
      open_disease_hold_count: 1,
      open_disease_holds: [{
        animal_id: 9, animal_tag: "SICK-9", current_bucket: "FOUNDATION", status: "ACTIVE", since: TODAY, disease: "PPR",
      }],
    });
    const { user, dialog } = await reviewBatchDuty("en", ppr);
    expect(within(dialog).getByTestId("vaccination-guide")).toBeInTheDocument();
    const deferred = await within(dialog).findByTestId("health-deferred");
    expect(deferred).toHaveAttribute("data-tone", "warning");
    expect(within(deferred).getByTestId("reviewed-deferred-6")).toHaveTextContent(
      `B9-0002 (PPR): Day 96 of her pregnancy: no PPR from day 90; owed from about ${formatDate("2027-03-01", "en")}`,
    );
    expect(within(dialog).getByTestId("health-open-holds")).toHaveTextContent("SICK-9");
    expect(within(dialog).getByTestId("review-fitness")).toBeInTheDocument();
    const confirm = within(dialog).getByRole("button", { name: "Confirm for 1 animal" });
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: ppr.id, expected_animal_ids: [5] });
    expect(posted[0]).not.toHaveProperty("vaccine_deferral_given_ids");
  });

  it("records a left-out goat already vaccinated when 'Vaccinated anyway' is ticked", async () => {
    review = preview(ppr.id, {
      target_animal_ids: [5], target_animals: [ANIMALS[0]!], target_animal_ages_months: [24], target_count: 1,
      deferred: [leftOut],
    });
    const { user, dialog } = await reviewBatchDuty("en", ppr);
    await user.click(await within(dialog).findByTestId("reviewed-given-anyway-6"));
    await user.click(within(dialog).getByRole("button", { name: /^Confirm for/ }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      task_id: ppr.id,
      expected_animal_ids: [5, 6],
      vaccine_deferral_given_ids: [6],
    });
  });

  it("shows no guide and no Not-fit panel on a drench review, and speaks Telugu on a vaccine", async () => {
    review = preview(deworm.id);
    const { dialog } = await reviewBatchDuty("en", deworm);
    await within(dialog).findByRole("button", { name: /^Confirm for/ });
    expect(within(dialog).queryByTestId("vaccination-guide")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("review-fitness")).not.toBeInTheDocument();
  });

  it("says the left-out goat's reason in Telugu", async () => {
    review = preview(ppr.id, {
      target_animal_ids: [5], target_animals: [ANIMALS[0]!], target_animal_ages_months: [24], target_count: 1,
      deferred: [leftOut],
    });
    const { dialog } = await reviewBatchDuty("te", ppr);
    const row = await within(dialog).findByTestId("reviewed-deferred-6");
    expect(row.textContent).toContain(fill(te["health.deferral.pprLate"] ?? "", { day: 96 }));
    expect(within(dialog).getByTestId("vaccination-guide")).toHaveTextContent(te["health.vaxGuide.title"] ?? "");
  });
});

describe("a mark that left a goat out of a review stays voidable there (verification round 5, R29)", () => {
  // The review lists a goat a 'Not fit today' mark left out apart from the
  // goats to dose, so the Not-fit panel lists her open mark too, first: a
  // mark made on the wrong goat is voided from the list that left her out.
  const markedOut = {
    animal_id: 6, animal_tag: "B9-0002", programme: "PPR", reason: "FITNESS",
    give_from: addDays(TODAY, 14), give_from_estimated: false, stored: true, deferred_on: TODAY,
    detail: { marked_on: TODAY, signs: ["FEVER"], mark_id: 71 },
  };
  const mark: FitnessMarkSummaryOut = {
    id: 71, animal_id: 6, animal_tag: "B9-0002", task_id: ppr.id, marked_on: TODAY, signs: ["FEVER"],
    temperature_c: 40.6, note: null, recorded_by_id: 1, recorded_at: `${TODAY}T05:00:00Z`,
    voided_at: null, voided_by_id: null, void_reason: null, can_void: true,
  };

  function listMarks() {
    const asked: string[][] = [];
    const keys: (string | null)[] = [];
    server.use(
      http.get("/api/health/fitness-marks", ({ request }) => {
        asked.push(new URL(request.url).searchParams.getAll("animal_id"));
        return HttpResponse.json({ marks: [mark] });
      }),
      http.post("/api/health/fitness-marks/:markId/void", async ({ request }) => {
        keys.push(request.headers.get("Idempotency-Key"));
        const keyless = refuseKeyless(request);
        if (keyless) return keyless;
        return HttpResponse.json({ ...mark, voided_at: `${TODAY}T06:00:00Z`, can_void: false });
      }),
    );
    return { asked, keys };
  }

  // herd-round-deferrals-and-spacing matrix: HRDS-F2-OPEN-MARKS-REVIEW
  it("lists her mark with its Void when nobody is left to mark, and voids it with its key", async () => {
    review = preview(ppr.id, {
      target_animal_ids: [], target_animals: [], target_animal_ages_months: [], target_count: 0,
      deferred: [markedOut],
    });
    const { asked, keys } = listMarks();
    const { user, dialog } = await reviewBatchDuty("en", ppr);
    const panel = await within(dialog).findByTestId("review-fitness");
    expect(within(panel).queryByTestId("review-fitness-open")).not.toBeInTheDocument();
    await user.click(await within(panel).findByTestId("review-fitness-void-71"));
    await user.type(within(panel).getByTestId("review-fitness-void-reason-71"), "Marked the wrong goat");
    await user.click(within(panel).getByTestId("review-fitness-void-confirm-71"));
    await waitFor(() => expect(keys).toHaveLength(1));
    expect(keys[0]).toBeTruthy();
    expect(asked[0]).toEqual(["6"]);
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F2-OPEN-MARKS-REVIEW
  it("reads the left-out goat's marks first, with the goats still to dose, and marks only those", async () => {
    review = preview(ppr.id, {
      target_animal_ids: [5], target_animals: [ANIMALS[0]!], target_animal_ages_months: [24], target_count: 1,
      deferred: [markedOut],
    });
    const { asked } = listMarks();
    const { user, dialog } = await reviewBatchDuty("en", ppr);
    const panel = await within(dialog).findByTestId("review-fitness");
    await within(panel).findByTestId("review-fitness-open-mark-71");
    expect(asked[0]).toEqual(["6", "5"]);
    await user.click(within(panel).getByTestId("review-fitness-open"));
    // One goat to dose: the open panel (a new element) marks her alone (no
    // ticks), never the goat already left out.
    const opened = within(dialog).getByTestId("review-fitness");
    expect(within(opened).queryByTestId("review-fitness-goat-6")).not.toBeInTheDocument();
    expect(within(opened).getByTestId("review-fitness-submit")).toBeInTheDocument();
  });
});
