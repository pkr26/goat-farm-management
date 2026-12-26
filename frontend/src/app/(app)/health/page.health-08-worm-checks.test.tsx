/**
 * health-08-worm-checks on the health page (register H08-GAP, CAL-DEWORMING).
 *
 * A review whose record is a drench or a PPR, Goat Pox, FMD, HS or CCPP dose
 * marks the listed goats whose other half of the pair is less than a week
 * from its date (drench_vaccine_gaps), with one note above the list; the
 * record still goes through (a soft warning, never a block). A one-animal
 * record asks GET /api/health/events/drench-gap-check before it is saved and
 * shows the goat's record as a note. A worm check's round shows the
 * worm-check guide: the dung sample, the pen limits by the pens' own labels,
 * the eyelid rules, the drug pairs and how the round closes; since the round-1
 * repair also the young kid's and the scouring kid's own lines, the nose rule,
 * the Bakrid lot and, on the June-October check, the fortnight's scoring of
 * every goat from 1 month. The page hands the linked duty's key to the round
 * panel, so that check's young-stock and batch-quarantine notes say the same.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  DrenchGapCheckOut,
  DrenchVaccineGapOut,
  HealthBulkTargetPreviewOut,
  HealthRoundOut,
  TaskOut,
} from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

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
const THREE_DAYS_AGO = addDays(TODAY, -3);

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
const PREKIDDING_TITLE =
  "Pre-kidding worm check (February 2027) — late-pregnant, kidding, nursing and kid pens: FAMACHA, one "
  + "pooled dung sample per pen; deworm at 200 eggs/g (kid pens 400): kid pens by the 3rd, all by the 5th";
const prekiddingCheck: TaskOut = {
  ...batchDuty(611, "prekidding_worm_check", 0, PREKIDDING_TITLE, "DEWORMING"),
  title: PREKIDDING_TITLE,
  title_args: { month: "February", year: 2027, due_date: TODAY },
  purchase_batch_id: null,
  action_url: "/health/new?task_id=611",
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

const drenched: DrenchVaccineGapOut = {
  animal_id: 5, animal_tag: "B9-0001", date: THREE_DAYS_AGO, kind: "DRENCH", name: "Albendazole + Ivermectin",
};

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

describe("the drench-vaccine spacing warning on a review (health-08-worm-checks, H08-GAP)", () => {
  it("marks the goat drenched three days ago on the PPR review, says why above the list, and records anyway", async () => {
    review = preview(ppr.id, { drench_vaccine_gaps: [drenched] });
    const { user, dialog } = await reviewBatchDuty("en", ppr);
    const mark = await within(dialog).findByTestId("reviewed-drench-gap-5");
    expect(mark).toHaveTextContent(
      `Dewormed on ${formatDate(THREE_DAYS_AGO, "en")} (Albendazole + Ivermectin): less than a week from this vaccine`,
    );
    expect(mark).toHaveAttribute("data-tone", "warning");
    expect(within(dialog).queryByTestId("reviewed-drench-gap-6")).not.toBeInTheDocument();
    const note = within(dialog).getByTestId("health-drench-gap");
    expect(note).toHaveTextContent(
      `1 listed goat was dewormed less than a week from ${formatDate(TODAY, "en")} (marked below). `
        + "Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS or CCPP vaccine when you can. "
        // herd-round-deferrals-and-spacing (R28): the camp sentence names who
        // still waits.
        + "Only a warning: at a government camp, the goats the app lists are vaccinated without "
        + "waiting. Never vaccinate a sick goat, or its pen while a disease hold is open; "
        + "vaccinate other pens only if the AHD vet agrees.",
    );
    // Never a block: the record goes through with both goats on it.
    const confirm = within(dialog).getByRole("button", { name: "Confirm for 2 animals" });
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: ppr.id, expected_animal_ids: [5, 6] });
  });

  it("names the vaccine on a drench review, in Telugu", async () => {
    const vaccinated: DrenchVaccineGapOut = {
      animal_id: 6, animal_tag: "B9-0002", date: THREE_DAYS_AGO, kind: "VACCINE", name: "FMD",
    };
    review = preview(deworm.id, { drench_vaccine_gaps: [vaccinated] });
    const { dialog } = await reviewBatchDuty("te", deworm);
    const mark = await within(dialog).findByTestId("reviewed-drench-gap-6");
    expect(mark).toHaveTextContent(
      fill(te["health.review.drenchGapVaccine"] ?? "", {
        date: formatDate(THREE_DAYS_AGO, "te"),
        programme: te["taskGen.programme.fmd"] ?? "",
      }),
    );
    expect(within(dialog).getByTestId("health-drench-gap")).toHaveTextContent(
      fill(te["health.form.drenchGapDrenchWarningOne"] ?? "", { count: 1, date: formatDate(TODAY, "te") }),
    );
    expect(within(dialog).getByTestId("health-drench-gap")).toHaveAttribute("data-kind", "VACCINE");
  });

  it("shows nothing when no listed goat is within a week", async () => {
    review = preview(ppr.id);
    const { dialog } = await reviewBatchDuty("en", ppr);
    await within(dialog).findByTestId("health-reviewed-snapshot");
    expect(within(dialog).queryByTestId("health-drench-gap")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId(/^reviewed-drench-gap-/)).not.toBeInTheDocument();
  });
});

describe("a one-animal record asks before it is saved (health-08-worm-checks, H08-GAP)", () => {
  it("notes the goat's drench for a PPR dose and saves the record anyway", async () => {
    gapCheck = { applies: true, drench_vaccine_gaps: [{ ...drenched, animal_id: 3, animal_tag: "G-003" }] };
    const { user, dialog } = await openDialog("en");
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Animal *" }));
    await user.click(await screen.findByRole("option", { name: /G-003/ }));
    await user.type(within(dialog).getByLabelText("Product name"), "Raksha PPR");
    const note = await within(dialog).findByTestId("health-drench-gap-animal", {}, { timeout: 3000 });
    expect(note).toHaveTextContent(
      `This goat was dewormed on ${formatDate(THREE_DAYS_AGO, "en")} (Albendazole + Ivermectin). `
        + "Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS or CCPP vaccine when you can.",
    );
    const asked = gapCheckQueries.at(-1)!;
    expect(asked.get("animal_id")).toBe("3");
    expect(asked.get("type")).toBe("VACCINE");
    expect(asked.get("product_name")).toBe("Raksha PPR");
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ animal_id: 3, product_name: "Raksha PPR" });
  });

  it("shows no note when the record is neither half of the pair", async () => {
    gapCheck = { applies: false, drench_vaccine_gaps: [] };
    const { user, dialog } = await openDialog("en");
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Animal *" }));
    await user.click(await screen.findByRole("option", { name: /G-003/ }));
    await user.type(within(dialog).getByLabelText("Product name"), "Raksha ET");
    await waitFor(() => expect(gapCheckQueries.length).toBeGreaterThan(0), { timeout: 3000 });
    expect(within(dialog).queryByTestId("health-drench-gap-animal")).not.toBeInTheDocument();
  });
});

describe("the worm-check guide beside a worm check's round (health-08-worm-checks, CAL-DEWORMING)", () => {
  it("states the sample, the pen limits by the pens' labels, the eyelid rules, the drugs and how it closes", async () => {
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", wormCheck);
    const guide = await within(dialog).findByTestId("worm-check-guide");
    expect(within(guide).getByText("How to work this worm check")).toBeInTheDocument();
    const limits = within(guide).getByTestId("worm-check-guide-limits");
    const label = (code: string) => enumLabel("bucket", code, "en");
    expect(limits).toHaveTextContent(
      `200 for ${label("PREGNANCY_LATE")}, ${label("DELIVERY")}, ${label("RECOVERY")}; `
        + `400 for ${label("MALE_KIDS")}, ${label("FEMALE_KIDS")}, ${label("FOUNDATION")}, ${label("BREEDING")}; `
        + `500 for ${label("PREGNANCY_EARLY")}, ${label("RESTING")}.`,
    );
    expect(limits).toHaveTextContent(
      `except, in ${label("FOUNDATION")}, ${label("BREEDING")}, ${label("PREGNANCY_EARLY")}, ${label("RESTING")}, `
        + "healthy adult does",
    );
    // A pen drench is the round's listed goats (2 months and older): the
    // nursing pen's young kids are drenched only at eyelid 4-5 or bottle jaw.
    expect(limits).toHaveTextContent(
      "deworm every goat of that pen on this round's list (2 months and older; "
        + "a younger kid only at eyelid score 4-5 or with bottle jaw)",
    );
    expect(within(guide).getByTestId("worm-check-guide-sample")).toHaveTextContent("fresh droppings from 10 goats");
    expect(within(guide).getByTestId("worm-check-guide-drugs")).toHaveTextContent(
      "No albendazole for females 6 months or older",
    );
    expect(within(guide).getByTestId("worm-check-guide-close")).toHaveTextContent("Checked — no drench needed");
  });

  it("is in Telugu with the pens' Telugu labels", async () => {
    const { user, dialog } = await openDialog("te");
    await linkDuty(user, dialog, "te", wormCheck);
    const guide = await within(dialog).findByTestId("worm-check-guide");
    expect(within(guide).getByText(te["health.wormCheck.title"] ?? "")).toBeInTheDocument();
    expect(within(guide).getByTestId("worm-check-guide-limits").textContent).toContain(
      `${enumLabel("bucket", "PREGNANCY_LATE", "te")}, ${enumLabel("bucket", "DELIVERY", "te")}, `
        + `${enumLabel("bucket", "RECOVERY", "te")} దొడ్లకు 200`,
    );
    expect(within(guide).getByTestId("worm-check-guide-limits").textContent).toContain(
      "ఈ రౌండ్ లిస్టులోని మేకలన్నిటికీ (2 నెలలు నిండినవి;",
    );
  });

  it("is not shown with a vaccination duty", async () => {
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", ppr);
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: "Purchase batch" })).toBeChecked());
    expect(within(dialog).queryByTestId("worm-check-guide")).not.toBeInTheDocument();
  });
});

describe("the worm-check guide's own lines for each group of goats (health-08-worm-checks repair)", () => {
  function withPrekiddingCheck() {
    const duties = [ppr, deworm, wormCheck, prekiddingCheck];
    server.use(
      http.get("/api/tasks", () => HttpResponse.json({
        today: duties, overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", ({ params }) =>
        HttpResponse.json(duties.find((task) => String(task.id) === params.taskId))),
      http.get("/api/health/rounds/:taskId", ({ params }) =>
        HttpResponse.json({ ...round(), task_id: Number(params.taskId) })),
    );
  }

  for (const language of ["en", "te"] as const) {
    it(`the August check: the June-October line, the young kid, scours, nose and Bakrid lines (${language})`, async () => {
      const { user, dialog } = await openDialog(language);
      await linkDuty(user, dialog, language, wormCheck);
      const guide = await within(dialog).findByTestId("worm-check-guide");
      for (const [id, key] of [
        ["wet-season", "health.wormCheck.wetSeason"],
        ["young-kid", "health.wormCheck.youngKid"],
        ["scours", "health.wormCheck.scours"],
        ["nose", "health.wormCheck.nose"],
        ["bakrid", "health.wormCheck.bakridLot"],
      ] as const) {
        expect(within(guide).getByTestId(`worm-check-guide-${id}`).textContent, id).toBe(translate(language, key));
      }
      const drugs = within(guide).getByTestId("worm-check-guide-drugs").textContent ?? "";
      expect(drugs.startsWith(language === "en" ? "Goats 2 months and older:" : "2 నెలలు నిండిన మేకలు:")).toBe(true);
    });
  }

  it("the February pre-kidding check: the same lines but no June-October line", async () => {
    withPrekiddingCheck();
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", prekiddingCheck);
    const guide = await within(dialog).findByTestId("worm-check-guide");
    for (const id of ["young-kid", "scours", "nose", "bakrid"]) {
      expect(within(guide).getByTestId(`worm-check-guide-${id}`), id).toBeInTheDocument();
    }
    expect(within(guide).queryByTestId("worm-check-guide-wet-season")).not.toBeInTheDocument();
  });

  it("a vaccination duty shows no guide", async () => {
    withPrekiddingCheck();
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", ppr);
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: "Purchase batch" })).toBeChecked());
    expect(within(dialog).queryByTestId("worm-check-guide")).not.toBeInTheDocument();
  });
});

describe("the linked worm check's key reaches the round panel (health-08-worm-checks repair)", () => {
  for (const language of ["en", "te"] as const) {
    it(`shows the June-October notes for the August check (${language})`, async () => {
      server.use(http.get("/api/health/rounds/:taskId", () => HttpResponse.json({
        ...round(), young_stock_animals: 2, young_stock_gap_components: ["Deworming"],
        young_stock_min_age_months: 2, quarantine_animals: 2,
      })));
      const { user, dialog } = await openDialog(language);
      await linkDuty(user, dialog, language, wormCheck);
      const young = await within(dialog).findByTestId("round-young-stock-note");
      expect(young).toHaveAttribute("data-note", "wet-check");
      expect(young.textContent).toBe(
        fill(translate(language, "health.round.youngStockNoteWetCheck"), { count: 2, age: 2 }),
      );
      const quarantine = within(dialog).getByTestId("round-quarantine-note");
      expect(quarantine).toHaveAttribute("data-note", "wet-check");
      expect(quarantine.textContent).toBe(
        fill(translate(language, "health.round.quarantineNoteWetCheck"), { count: 2 }),
      );
      expect(within(dialog).getByTestId("worm-check-guide-scours")).toBeInTheDocument();
    });
  }
});
