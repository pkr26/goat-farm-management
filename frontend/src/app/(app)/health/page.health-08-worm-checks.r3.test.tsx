/**
 * health-08-worm-checks, verification round 3 repair, on the health page: how
 * a worm check is recorded.
 *
 * A pen's record through a herd round writes the round's dose for every goat
 * the pen's review lists: the review has no way to leave a listed goat out,
 * and Record sends the whole reviewed list. On a worm check the register
 * deworms only the goats and pens its rules pick (Q8, CAL-DEWORMING), so the
 * goats checked and not dewormed must be excluded on the round panel BEFORE
 * their pen is recorded. Every surface of the dialog that says how the check
 * is recorded says so, in that order, on a worm check only:
 * - the guide's closing line (round 3's order);
 * - the round panel's explainer, in place of "record ... for every listed
 *   animal";
 * - the scope hint under "Apply to", in place of "record ... for the declared
 *   animals in this pen";
 * - a note on the pen review, above the list its Record writes. It is a note,
 *   never a block: the record goes through with the reviewed goats.
 * Linking a worm check prefills no product: its title's dash leads to the
 * check's instructions, never a drug, and at over the product box's 120
 * characters they refused every pen review until the crew cleared the box.
 * A vaccination round keeps its general explainer and hint, and its pen review
 * has no such note.
 * Round 4: each of these surfaces keeps a pen's goats on the check until its
 * egg count is back from the lab (an exclusion is final and the check closes
 * once nothing is left, while the count decides the pen's drench), and a goat
 * dewormed on the check day is recorded on the goat itself.
 * The Telugu strings await the owner's native-speaker review.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, HealthRoundOut, TaskOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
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

function herdDuty(id: number, key: string | null, title: string, category: TaskOut["category"],
  args: TaskOut["title_args"]): TaskOut {
  return {
    id, title, title_key: key, title_args: { ...args, due_date: TODAY },
    due_date: TODAY, status: "PENDING", category, auto_generated: key !== null, animal_id: null,
    purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2026-01-01T00:00:00Z", created_by_id: null, action_url: `/health/new?task_id=${id}`,
  };
}

const WORM_CHECK_TITLE =
  "Worm check (August 2027) — FAMACHA and Five Point Check, every goat from 1 month (list: 2 months+); "
  + "one pooled dung sample per pen; deworm only by the rules: kid pens by the 3rd, all by the 5th";
const PREKIDDING_TITLE =
  "Pre-kidding worm check (February 2027) — late-pregnant, kidding, nursing and kid pens: FAMACHA, one "
  + "pooled dung sample per pen; deworm at 200 eggs/g (kid pens 400): kid pens by the 3rd, all by the 5th";
const KID_PEN_TITLE =
  "Kid-pen worm count (April 2027) — FAMACHA and one pooled dung sample per kid pen; deworm a pen at "
  + "400 eggs/g or more, at least 7 days before next month's 4-month vaccines";

const CHECKS: readonly TaskOut[] = [
  herdDuty(710, "deworming_round", WORM_CHECK_TITLE, "DEWORMING", { month: "August", year: 2027 }),
  herdDuty(711, "prekidding_worm_check", PREKIDDING_TITLE, "DEWORMING", { month: "February", year: 2027 }),
  herdDuty(712, "kid_pen_worm_count", KID_PEN_TITLE, "DEWORMING", { month: "April", year: 2027 }),
];
const wormCheck = CHECKS[0]!;
const pprRound = herdDuty(720, null, "Herd PPR round", "VACCINE", {});
const DUTIES = [...CHECKS, pprRound];

function component(taskId: number): string {
  return taskId === pprRound.id ? "PPR" : "Deworming";
}

function round(taskId: number): HealthRoundOut {
  return {
    task_id: taskId, task_status: "PENDING", initialized: true, snapshot_at: `${TODAY}T00:30:00Z`,
    required_components: [component(taskId)], total_targets: 3, excluded_targets: 0, covered_targets: 0,
    remaining_units: 3, available_additions: 0, quarantine_animals: 0, quarantine_joins_on_release: true,
    young_stock_animals: 0, young_stock_gap_components: [], young_stock_min_age_months: null,
    combined_targets: [], targets: [], limit: 50, offset: 0,
  };
}

const LISTED = [
  { id: 5, tag_number: "F-0005", name: null },
  { id: 6, tag_number: "F-0006", name: null },
  { id: 7, tag_number: "F-0007", name: null },
];

let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: DUTIES, overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json(DUTIES.find((task) => String(task.id) === params.taskId))),
    http.get("/api/health/rounds/:taskId", ({ params }) => HttpResponse.json(round(Number(params.taskId)))),
    http.get("/api/health/events/et-repeat-check", () => HttpResponse.json({ gives_et: false, recent_et_doses: [] })),
    http.get("/api/health/events/drench-gap-check", () => HttpResponse.json({ applies: false, drench_vaccine_gaps: [] })),
    http.post("/api/health/events/preview", async ({ request }) => {
      const target = (await request.json()) as Record<string, unknown>;
      const preview: HealthBulkTargetPreviewOut = {
        scope: "bucket", bucket: "FOUNDATION", purchase_batch_id: null, task_id: Number(target.task_id),
        round_component: (target.round_component ?? null) as string | null,
        target_animal_ids: LISTED.map((animal) => animal.id),
        target_animals: LISTED,
        target_animal_ages_months: LISTED.map(() => 30),
        target_count: LISTED.length, max_targets: 250, has_more: false, matching_count: null,
        target_animal_also_asked_by: [],
        already_dosed: [],
        drench_vaccine_gaps: [],
      };
      return HttpResponse.json(preview);
    }),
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

async function openDialog(language: Language) {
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

/** Link the duty, then review the Foundation pen for the round's component,
 *  as the crew does on the health page. */
async function reviewPen(language: Language, task: TaskOut) {
  const { user, dialog } = await openDialog(language);
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBucket") })).toBeChecked());
  await user.click(within(dialog).getByRole("combobox", { name: translate(language, "health.form.bucketLabel") }));
  await user.click(await screen.findByRole("option", { name: enumLabel("bucket", "FOUNDATION", language) }));
  fireEvent.change(
    await within(dialog).findByRole("combobox", { name: translate(language, "health.round.component") }),
    { target: { value: component(task.id) } },
  );
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
  await within(dialog).findByTestId("health-reviewed-snapshot");
  return { user, dialog };
}

describe("a worm check's pen review says its Record writes every listed goat (round 3)", () => {
  for (const language of ["en", "te"] as const) {
    it.each(CHECKS.map((task) => ({ key: task.title_key, task })))(
      `$key: the note above the list, the worm-check hint and explainer (${language})`,
      async ({ task }) => {
        const { dialog } = await reviewPen(language, task);
        const note = within(dialog).getByTestId("health-worm-check-review-note");
        expect(note.textContent).toBe(translate(language, "health.form.wormCheckReviewNote"));
        expect(note).toHaveAttribute("role", "note");
        expect(note).toHaveAttribute("data-tone", "warning");
        // Above the list the Record writes.
        const list = within(dialog).getByRole("list", { name: translate(language, "health.form.reviewedListLabel") });
        expect(note.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

        const hint = within(dialog).getByTestId("health-herd-round-scope-hint");
        expect(hint).toHaveAttribute("data-note", "worm-check");
        expect(hint.textContent).toBe(translate(language, "health.form.herdRoundScopeHintWormCheck"));
        const explainer = within(dialog).getByTestId("round-explainer");
        expect(explainer).toHaveAttribute("data-note", "worm-check");
        expect(explainer.textContent).toBe(translate(language, "health.round.explainerWormCheck"));
      },
    );
  }

  it("says to exclude first and review again, and never blocks the record", async () => {
    const { user, dialog } = await reviewPen("en", wormCheck);
    // No product prefilled from the title: the crew types the drug given.
    expect(within(dialog).getByLabelText("Product name")).toHaveValue("");
    const note = within(dialog).getByTestId("health-worm-check-review-note").textContent ?? "";
    expect(note).toContain("recording this pen marks every goat listed below as dewormed");
    expect(note).toContain("do not record yet: first exclude it in the Herd round progress panel above");
    expect(note).toContain("'Checked — no drench needed'");
    expect(note).toContain("then review this pen again");
    // Round 4: no exclusion before the pen's egg count is back from the lab.
    expect(note).toContain("Wait for this pen's egg count from the lab before you exclude any of its goats");
    const hint = within(dialog).getByTestId("health-herd-round-scope-hint").textContent ?? "";
    expect(hint).toContain("a pen's record writes a deworming for every goat its review lists, so first exclude");
    expect(hint).toContain("each pen only once its egg count is back from the lab");
    expect(hint).not.toContain("for the declared animals in this pen");
    // The guide's closing line, in the same dialog: the check day's drenches
    // on the goat itself, then (round 4) the wait for each pen's egg count,
    // and only then the exclusions before the pen's record.
    const close = within(dialog).getByTestId("worm-check-guide-close").textContent ?? "";
    expect(close.startsWith("On the check day, deworm at once each listed goat the eyelid rules pick and record it "
      + "on the goat itself")).toBe(true);
    const wait = close.indexOf("Wait for each pen's egg count from the lab before you exclude any of its goats");
    expect(wait).toBeGreaterThan(-1);
    expect(close.indexOf("When a pen's count is back, first exclude")).toBeGreaterThan(wait);
    expect(close.indexOf("Only then review each pen")).toBeGreaterThan(close.indexOf("press 'Exclude selected targets'"));

    // A note only: the crew who excluded first records the goats still listed.
    const confirm = within(dialog).getByRole("button", { name: "Confirm for 3 animals" });
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "bucket", bucket: "FOUNDATION", task_id: wormCheck.id, expected_animal_ids: [5, 6, 7],
    });
  });
});

describe("a vaccination round keeps its general words and has no worm-check note (round 3)", () => {
  for (const language of ["en", "te"] as const) {
    it(`the herd PPR round's pen review (${language})`, async () => {
      const { dialog } = await reviewPen(language, pprRound);
      expect(within(dialog).queryByTestId("health-worm-check-review-note")).not.toBeInTheDocument();
      const hint = within(dialog).getByTestId("health-herd-round-scope-hint");
      expect(hint).toHaveAttribute("data-note", "general");
      expect(hint.textContent).toBe(translate(language, "health.form.herdRoundScopeHint"));
      const explainer = within(dialog).getByTestId("round-explainer");
      expect(explainer).toHaveAttribute("data-note", "general");
      expect(explainer.textContent).toBe(translate(language, "health.round.explainer"));
      expect(within(dialog).queryByTestId("worm-check-guide")).not.toBeInTheDocument();
    });
  }
});
