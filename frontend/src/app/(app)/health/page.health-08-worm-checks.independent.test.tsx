/**
 * health-08-worm-checks independent verification (round 1) on the health page.
 *
 * Written by the cluster's independent tester from the register (H08-GAP,
 * CAL-DEWORMING), aiming at what the cluster's own page tests leave out:
 * - a one-animal deworming record asks for the goat's vaccine records
 *   before it is saved, with no product typed, and words the note from the
 *   vaccine's side; in English and Telugu; the record still saves;
 * - an ivermectin injection recorded as a treatment asks too (a
 *   macrocyclic lactone is a drench for the spacing); a treatment with no
 *   product never asks;
 * - a review marking two goats uses the plural note;
 * - the pre-kidding worm check's round shows the worm-check guide.
 * The Telugu strings await the owner's native-speaker review.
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
import { interpolate, LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
import { chooseEventType, chooseEventTypeTelugu } from "@/test/explicit-choices";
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
const TWO_DAYS_AGO = addDays(TODAY, -2);

function duty(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 0, title: "", title_key: null, title_args: {}, due_date: TODAY, status: "PENDING",
    category: "VACCINE", auto_generated: true, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: null, assigned_user_id: null, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-01-01T00:00:00Z",
    created_by_id: null, action_url: null,
    ...overrides,
  };
}

const pprBatchDuty = duty({
  id: 495,
  title: "[Batch #9] Day 10: vaccinate PPR (live viral, SC)",
  title_key: "quarantine_ppr_vaccine",
  title_args: { batch_id: 9, day: 10, due_date: TODAY },
  purchase_batch_id: 9,
  action_url: "/health/new?task_id=495&purchase_batch_id=9",
});

const preKiddingCheck = duty({
  id: 620,
  title: "Pre-kidding worm check (February 2027) — late-pregnant, kidding, nursing and kid pens: FAMACHA, "
    + "one pooled dung sample per pen; deworm at 200 eggs/g (kid pens 400): kid pens by the 3rd, all by the 5th",
  title_key: "prekidding_worm_check",
  title_args: { month: "February", year: 2027, due_date: TODAY },
  category: "DEWORMING",
  action_url: "/health/new?task_id=620",
});

const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
];

function preview(extra: Partial<HealthBulkTargetPreviewOut> = {}): HealthBulkTargetPreviewOut {
  return {
    scope: "batch", bucket: null, purchase_batch_id: 9, task_id: pprBatchDuty.id, round_component: null,
    target_animal_ids: [5, 6], target_animals: ANIMALS, target_animal_ages_months: [24, 24],
    target_count: 2, max_targets: 250, has_more: false, matching_count: null,
    target_animal_also_asked_by: [], already_dosed: [],
    ...extra,
  };
}

function preKiddingRound(): HealthRoundOut {
  return {
    task_id: preKiddingCheck.id, task_status: "PENDING", initialized: true, snapshot_at: `${TODAY}T00:30:00Z`,
    required_components: ["Deworming"], total_targets: 3, excluded_targets: 0, covered_targets: 0,
    remaining_units: 3, available_additions: 0, quarantine_animals: 0, quarantine_joins_on_release: true,
    young_stock_animals: 1, young_stock_gap_components: ["Deworming"], young_stock_min_age_months: 2,
    combined_targets: [], targets: [], limit: 50, offset: 0,
  };
}

const fmdTwoDaysAgo: DrenchVaccineGapOut = {
  animal_id: 3, animal_tag: "G-003", date: TWO_DAYS_AGO, kind: "VACCINE", name: "FMD",
};

let review: HealthBulkTargetPreviewOut;
let gapCheck: DrenchGapCheckOut;
let gapCheckQueries: URLSearchParams[];
let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  gapCheckQueries = [];
  gapCheck = { applies: false, drench_vaccine_gaps: [] };
  review = preview();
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
      today: [pprBatchDuty, preKiddingCheck], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([pprBatchDuty, preKiddingCheck].find((task) => String(task.id) === params.taskId))),
    http.get("/api/health/rounds/:taskId", () => HttpResponse.json(preKiddingRound())),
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

async function pickGoat(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, language: "en" | "te") {
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.animalLabel") }));
  await user.click(await screen.findByRole("option", { name: /G-003/ }));
}

async function linkDuty(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, task: TaskOut) {
  await user.click(await within(dialog).findByLabelText(translate("en", "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, "en");
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
}

describe("a one-animal drench asks for the goat's vaccines (health-08-worm-checks, H08-GAP)", () => {
  it("asks with no product typed, says which vaccine was given and saves anyway", async () => {
    gapCheck = { applies: true, drench_vaccine_gaps: [fmdTwoDaysAgo] };
    const { user, dialog } = await openDialog("en");
    await chooseEventType(user, dialog, enumLabel("eventType", "DEWORMING", "en"));
    await pickGoat(user, dialog, "en");
    const note = await within(dialog).findByTestId("health-drench-gap-animal", {}, { timeout: 3000 });
    expect(note).toHaveTextContent(
      `This goat had a ${translate("en", "taskGen.programme.fmd")} vaccine on ${formatDate(TWO_DAYS_AGO, "en")}. `
        + "Keep at least a week between that vaccine and a deworming when you can. "
        + "Only a warning: a goat with eyelid score 4-5 or bottle jaw is dewormed at once.",
    );
    const asked = gapCheckQueries.at(-1)!;
    expect(asked.get("animal_id")).toBe("3");
    expect(asked.get("type")).toBe("DEWORMING");
    expect(asked.has("product_name")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ animal_id: 3, type: "DEWORMING" });
  });

  it("says it in Telugu on a Telugu screen", async () => {
    gapCheck = { applies: true, drench_vaccine_gaps: [fmdTwoDaysAgo] };
    const { user, dialog } = await openDialog("te");
    await chooseEventTypeTelugu(user, dialog, "DEWORMING");
    await pickGoat(user, dialog, "te");
    const note = await within(dialog).findByTestId("health-drench-gap-animal", {}, { timeout: 3000 });
    expect(note).toHaveTextContent(
      interpolate(te["health.form.drenchGapAnimalVaccine"] ?? "", {
        programme: te["taskGen.programme.fmd"] ?? "",
        date: formatDate(TWO_DAYS_AGO, "te"),
      }),
    );
  });

  it("asks for an ivermectin injection recorded as a treatment, never for a bare treatment", async () => {
    gapCheck = { applies: true, drench_vaccine_gaps: [fmdTwoDaysAgo] };
    const { user, dialog } = await openDialog("en");
    await chooseEventType(user, dialog, enumLabel("eventType", "TREATMENT", "en"));
    await pickGoat(user, dialog, "en");
    // No product yet: nothing to ask (a treatment is a drench only by its product).
    await new Promise((resolve) => setTimeout(resolve, 700));
    expect(gapCheckQueries).toHaveLength(0);
    expect(within(dialog).queryByTestId("health-drench-gap-animal")).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Product name"), "Ivermectin 1% injection");
    await within(dialog).findByTestId("health-drench-gap-animal", {}, { timeout: 3000 });
    const asked = gapCheckQueries.at(-1)!;
    expect(asked.get("type")).toBe("TREATMENT");
    expect(asked.get("product_name")).toBe("Ivermectin 1% injection");
  });
});

describe("a review marking several goats (health-08-worm-checks, H08-GAP)", () => {
  it("counts them in the plural note and marks each", async () => {
    review = preview({
      drench_vaccine_gaps: [
        { animal_id: 5, animal_tag: "B9-0001", date: TWO_DAYS_AGO, kind: "DRENCH", name: "Closantel" },
        { animal_id: 6, animal_tag: "B9-0002", date: addDays(TODAY, -6), kind: "DRENCH", name: null },
      ],
    });
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, pprBatchDuty);
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: translate("en", "health.form.scopeBatch") })).toBeChecked());
    await user.click(within(dialog).getByRole("button", { name: translate("en", "health.form.reviewTargets") }));
    const note = await within(dialog).findByTestId("health-drench-gap");
    expect(note).toHaveTextContent(
      `2 listed goats were dewormed less than a week from ${formatDate(TODAY, "en")} (marked below).`,
    );
    expect(within(dialog).getByTestId("reviewed-drench-gap-5")).toHaveTextContent(
      `Dewormed on ${formatDate(TWO_DAYS_AGO, "en")} (Closantel): less than a week from this vaccine`,
    );
    expect(within(dialog).getByTestId("reviewed-drench-gap-6")).toHaveTextContent(
      `Dewormed on ${formatDate(addDays(TODAY, -6), "en")}: less than a week from this vaccine`,
    );
    expect(within(dialog).getByTestId("reviewed-drench-gap-6").textContent).not.toContain("()");
  });
});

describe("the pre-kidding worm check's guide (health-08-worm-checks, CAL-DEWORMING)", () => {
  it("shows the guide beside the 1 February check's round", async () => {
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, preKiddingCheck);
    const guide = await within(dialog).findByTestId("worm-check-guide");
    expect(within(guide).getByText("How to work this worm check")).toBeInTheDocument();
    expect(within(guide).getByTestId("worm-check-guide-limits")).toHaveTextContent(
      `200 for ${enumLabel("bucket", "PREGNANCY_LATE", "en")}`,
    );
  });
});

// ---------------------------------------------------------------------------
// Verification round 2 (independent tester)
// ---------------------------------------------------------------------------
// The tablet's Record link opens /health/new?task_id=…, which lands here as
// /health?task_id=…&create=1. The duty may be outside the tabs' bounded
// window: the page then links it by its exact id (GET /api/tasks/{id}). The
// round-1 repair hands the linked duty's key to the round panel and the
// guide; on that path too, the August check must show its June-October notes.
const augustCheck = duty({
  id: 630,
  title: "Worm check (August 2027) — FAMACHA and Five Point Check, every goat from 1 month "
    + "(list: 2 months+); one pooled dung sample per pen; deworm only by the rules: kid pens by "
    + "the 3rd, all by the 5th",
  title_key: "deworming_round",
  title_args: { month: "August", year: 2027, due_date: TODAY },
  category: "DEWORMING",
  action_url: "/health/new?task_id=630",
});

describe("the tablet's Record link to the August check (round 2)", () => {
  for (const language of ["en", "te"] as const) {
    it(`links the duty by its id and shows its June-October notes and guide (${language})`, async () => {
      server.use(
        // The tabs do not list it (outside their window) ...
        http.get("/api/tasks", () => HttpResponse.json({
          today: [pprBatchDuty], overdue: [], upcoming: [], awaiting: [], completed: [],
          completed_total: 0, completed_limit: 50, completed_offset: 0,
        })),
        // ... the exact-id lookup does.
        http.get("/api/tasks/:taskId", ({ params }) =>
          String(params.taskId) === String(augustCheck.id)
            ? HttpResponse.json(augustCheck)
            : HttpResponse.json({ detail: "Task not found" }, { status: 404 })),
        http.get("/api/health/rounds/:taskId", () => HttpResponse.json({
          ...preKiddingRound(), task_id: augustCheck.id, young_stock_animals: 2,
          young_stock_gap_components: ["Deworming"], young_stock_min_age_months: 2, quarantine_animals: 1,
        })),
      );
      if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      window.history.replaceState({}, "", `/health?task_id=${augustCheck.id}&create=1`);
      renderWithProviders(
        <LanguageProvider>
          <HealthPage />
        </LanguageProvider>,
      );
      const dialog = await screen.findByRole("dialog");
      const young = await within(dialog).findByTestId("round-young-stock-note");
      expect(young).toHaveAttribute("data-note", "wet-check");
      expect(young.textContent).toBe(
        interpolate(translate(language, "health.round.youngStockNoteWetCheck"), { count: 2, age: 2 }),
      );
      const quarantine = within(dialog).getByTestId("round-quarantine-note");
      expect(quarantine).toHaveAttribute("data-note", "wet-check");
      expect(quarantine.textContent).toBe(
        interpolate(translate(language, "health.round.quarantineNoteWetCheckOne"), { count: 1 }),
      );
      const guide = within(dialog).getByTestId("worm-check-guide");
      expect(within(guide).getByTestId("worm-check-guide-wet-season").textContent).toBe(
        translate(language, "health.wormCheck.wetSeason"),
      );
      expect(within(guide).getByTestId("worm-check-guide-young-kid").textContent).toBe(
        translate(language, "health.wormCheck.youngKid"),
      );
    });
  }
});

// ---------------------------------------------------------------------------
// Verification round 5 (independent tester)
// ---------------------------------------------------------------------------
// Round 4 sends every goat dewormed on a worm check's day to its own record:
// "record it on the goat itself (set Linked duty to none, then pick Single
// animal): it counts for this check", on the guide's close line, the round
// panel's explainer, the scope hint and the pen review's note. The crew
// reaches the check from the tablet's Record link, so this walks that path as
// written, in both languages: the August check opens linked (Single animal is
// shut while a herd duty is linked), the Linked duty is set to none, Single
// animal is the scope, and the goat's deworming saves as its own record with
// no duty, asking the one-animal drench-vaccine check on its own.
describe("the close line's on-the-goat path from the tablet's Record link (round 5)", () => {
  for (const language of ["en", "te"] as const) {
    it(`unlinks the August check and saves the goat's own deworming, with no duty (${language})`, async () => {
      server.use(
        http.get("/api/tasks", () => HttpResponse.json({
          today: [augustCheck], overdue: [], upcoming: [], awaiting: [], completed: [],
          completed_total: 0, completed_limit: 50, completed_offset: 0,
        })),
        http.get("/api/tasks/:taskId", ({ params }) =>
          String(params.taskId) === String(augustCheck.id)
            ? HttpResponse.json(augustCheck)
            : HttpResponse.json({ detail: "Task not found" }, { status: 404 })),
        http.get("/api/health/rounds/:taskId", () => HttpResponse.json({
          ...preKiddingRound(), task_id: augustCheck.id, young_stock_animals: 0, quarantine_animals: 0,
        })),
      );
      gapCheck = { applies: true, drench_vaccine_gaps: [fmdTwoDaysAgo] };
      if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      window.history.replaceState({}, "", `/health?task_id=${augustCheck.id}&create=1`);
      const user = userEvent.setup();
      renderWithProviders(
        <LanguageProvider>
          <HealthPage />
        </LanguageProvider>,
      );
      const dialog = await screen.findByRole("dialog");
      // Linked: the guide and the panel name the path; Single animal is shut.
      const guide = await within(dialog).findByTestId("worm-check-guide");
      const close = within(guide).getByTestId("worm-check-guide-close").textContent ?? "";
      expect(close).toBe(translate(language, "health.wormCheck.close"));
      expect(close).toContain(translate(language, "health.form.linkedDutyLabel"));
      expect(close).toContain(translate(language, "health.form.scopeAnimal"));
      expect(await within(dialog).findByTestId("round-explainer")).toHaveAttribute("data-note", "worm-check");
      const single = () =>
        within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeAnimal") });
      await waitFor(() => expect(single()).toBeDisabled());

      // "set Linked duty to none ..."
      await user.click(within(dialog).getByLabelText(translate(language, "health.form.linkedDutyLabel")));
      await user.click(await screen.findByRole("option", { name: translate(language, "common.none") }));
      // "... then pick Single animal": it is open again (and chosen).
      await waitFor(() => expect(single()).toBeEnabled());
      if (!(single() as HTMLInputElement).checked) await user.click(single());
      expect(single()).toBeChecked();
      expect(within(dialog).queryByTestId("worm-check-guide")).not.toBeInTheDocument();
      expect(within(dialog).queryByTestId("round-explainer")).not.toBeInTheDocument();

      if (language === "te") await chooseEventTypeTelugu(user, dialog, "DEWORMING");
      else await chooseEventType(user, dialog, enumLabel("eventType", "DEWORMING", "en"));
      await pickGoat(user, dialog, language);
      await user.type(
        within(dialog).getByLabelText(translate(language, "health.form.productNameLabel")),
        "Fenbendazole",
      );
      // The goat's own drench asks for its vaccines, judged on its own.
      await within(dialog).findByTestId("health-drench-gap-animal", {}, { timeout: 3000 });
      const asked = gapCheckQueries.at(-1)!;
      expect(asked.get("animal_id")).toBe("3");
      expect(asked.get("type")).toBe("DEWORMING");
      expect(asked.has("task_id")).toBe(false);

      await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.save") }));
      await waitFor(() => expect(posted).toHaveLength(1));
      expect(posted[0]).toMatchObject({
        scope: "animal", animal_id: 3, type: "DEWORMING", product_name: "Fenbendazole", task_id: null,
      });
    });
  }
});
