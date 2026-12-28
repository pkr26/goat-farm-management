/**
 * quarantine-v2 round A: the independent tester's health-page cases.
 *
 * - Every reason a quarantine step's list leaves a goat out of reads in the
 *   worker's Telugu, with her tag and date filled in, and ALREADY_DOSED stays
 *   hfu-17's own line (never a second 'not listed' row).
 * - The 'Not drinking: drench later' tick: unticking takes the goat back onto
 *   the record; the tick is offered on a drench catch-up too, never on a
 *   vaccine step.
 * - A quarantine vaccine step's dose form carries the one 'Before you
 *   vaccinate' procedure with its safety bullets, in English and Telugu.
 * - One vaccine of ET + TT is only for the quarantine ET + TT steps: the
 *   kidding's ET + TT duty still needs both.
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
  VaccineDeferralOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type MessageKey } from "@/lib/i18n";
import { resolveTaskTitle } from "@/lib/task-title";
import { toast } from "@/lib/toast";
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
const LATER = "2027-04-20";

function task(
  id: number,
  key: string,
  english: string,
  category: TaskOut["category"],
  extra: Partial<TaskOut> = {},
): TaskOut {
  return {
    id, title: english, title_key: key, title_args: { batch_id: 9, day: 11, due_date: TODAY },
    due_date: TODAY, status: "PENDING", category, auto_generated: true, animal_id: null,
    purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2027-03-01T00:00:00Z", created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=9`,
    ...extra,
  };
}

const ppr = task(
  501, "quarantine_ppr_vaccine",
  "[Batch #9] Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises",
  "VACCINE",
);
const drenchCatchUp = task(
  502, "quarantine_drench_catch_up",
  "[Batch #9] Quarantine drench catch-up (the four drugs by each goat's weight, by mouth): B9-0001, B9-0002",
  "DEWORMING",
  { title_args: { batch_id: 9, day: 5, due_date: TODAY, animal_ids: [5, 6], tags: ["B9-0001", "B9-0002"] } },
);
const pprCatchUp = task(
  503, "quarantine_catch_up_ppr",
  "[Batch #9] PPR catch-up in quarantine (live, 1 ml under the skin): B9-0001, B9-0002",
  "VACCINE",
  { title_args: { batch_id: 9, day: 18, due_date: TODAY, animal_ids: [5, 6], tags: ["B9-0001", "B9-0002"] } },
);
const postKiddingEtTt = task(
  504, "post_kidding_et_tt", "Post-kidding ET + TT vaccine: D-0007", "VACCINE",
  {
    animal_id: 3, purchase_batch_id: null,
    title_args: { tag: "D-0007", due_date: TODAY },
    action_url: "/health/new?task_id=504&animal_id=3",
  },
);
const TASKS = [ppr, drenchCatchUp, pprCatchUp, postKiddingEtTt];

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
      animals: [{ id: 3, tag_number: "D-0007", name: null, current_bucket: "RECOVERY", purchase_date: null }],
      total: 1, limit: 50, offset: 0,
    })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 3 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: TASKS, overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json(TASKS.find((item) => String(item.id) === params.taskId))),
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

async function linkDuty(language: "en" | "te", duty: TaskOut) {
  const { user, dialog } = await openDialog(language);
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(duty, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  return { user, dialog };
}

async function reviewBatchDuty(language: "en" | "te", duty: TaskOut) {
  const { user, dialog } = await linkDuty(language, duty);
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
  return { user, dialog };
}

const PLACEHOLDER = /\{\w+\}/;

describe("why a quarantine step leaves a goat out, in Telugu (quarantine-v2)", () => {
  it("fills every reason's tag, vaccine and date, and keeps ALREADY_DOSED as hfu-17's own line", async () => {
    review = preview(ppr.id, [5], {
      already_dosed: [{ animal_id: 7, animal_tag: "B9-0003", component: "PPR", date: EARLIER, left_out: true }],
      not_listed: [
        { animal_id: 7, animal_tag: "B9-0003", reason: "ALREADY_DOSED", component: "PPR", date: EARLIER },
        { animal_id: 11, animal_tag: "K-11", reason: "BELOW_AGE", component: "PPR", date: LATER },
        { animal_id: 12, animal_tag: "K-12", reason: "NOT_APPLICABLE", component: "PPR", date: LATER },
        { animal_id: 13, animal_tag: "K-13", reason: "BELOW_DRENCH_AGE", component: "Deworming", date: LATER },
        { animal_id: 14, animal_tag: "K-14", reason: "FULL_COMBINATION", component: "Deworming", date: EARLIER },
        { animal_id: 15, animal_tag: "K-15", reason: "BOOSTER_NOT_DUE", component: "FMD", date: LATER },
        { animal_id: 16, animal_tag: "K-16", reason: "BOOSTER_NOT_DUE", component: "FMD", date: null },
        { animal_id: 17, animal_tag: "K-17", reason: "COURSE_COMPLETE", component: "FMD", date: EARLIER },
      ],
    });
    const { dialog } = await reviewBatchDuty("te", ppr);
    const block = await within(dialog).findByTestId("health-not-listed");
    expect(block).toHaveTextContent(translate("te", "health.review.notListedHeading"));
    expect(within(dialog).queryByTestId("reviewed-not-listed-7")).not.toBeInTheDocument();
    const dated: Record<number, string | null> = {
      11: LATER, 12: LATER, 13: LATER, 14: EARLIER, 15: LATER, 16: null, 17: EARLIER,
    };
    for (const [id, when] of Object.entries(dated)) {
      const row = within(dialog).getByTestId(`reviewed-not-listed-${id}`);
      const text = row.textContent ?? "";
      expect(text, id).toContain(`K-${id}`);
      expect(text, id).toMatch(/[\u0C00-\u0C7F]/);
      expect(text, id).not.toMatch(PLACEHOLDER);
      expect(text, id).not.toMatch(/\b(too young|booster|course complete|not on this list|already had)\b/i);
      if (when !== null) expect(text, id).toContain(formatDate(when, "te"));
    }
    expect(within(dialog).getByTestId("reviewed-not-listed-12")).toHaveAttribute("data-reason", "NOT_APPLICABLE");
  });

  it("reads a reason a newer server sends as the generic line", async () => {
    review = preview(ppr.id, [5], {
      not_listed: [
        { animal_id: 18, animal_tag: "K-18", reason: "SOMETHING_NEW" as BatchDutyNotListedOut["reason"], component: null, date: null },
      ],
    });
    const { dialog } = await reviewBatchDuty("en", ppr);
    expect(await within(dialog).findByTestId("reviewed-not-listed-18")).toHaveTextContent(
      translate("en", "health.review.notListedOther", { tag: "K-18" }),
    );
  });
});

describe("the 'Not drinking: drench later' tick (quarantine-v2, R10)", () => {
  it("is offered on a drench catch-up, and unticking puts the goat back on the record", async () => {
    review = preview(drenchCatchUp.id, [5, 6]);
    const { user, dialog } = await reviewBatchDuty("en", drenchCatchUp);
    const tick = await within(dialog).findByTestId("reviewed-drench-later-6");
    await user.click(tick);
    expect(tick).toBeChecked();
    await user.click(tick);
    expect(tick).not.toBeChecked();
    const confirm = within(dialog).getByRole("button", { name: /^Confirm for 2 animals/ });
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: drenchCatchUp.id, expected_animal_ids: [5, 6] });
    expect(posted[0]).not.toHaveProperty("drench_later_ids");
  });

  it("is never offered on a vaccine step", async () => {
    review = preview(pprCatchUp.id, [5, 6]);
    const { dialog } = await reviewBatchDuty("en", pprCatchUp);
    await within(dialog).findByRole("button", { name: /^Confirm for 2 animals/ });
    expect(within(dialog).queryByTestId("reviewed-drench-later-5")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("reviewed-drench-later-6")).not.toBeInTheDocument();
  });
});

describe("'Before you vaccinate' on a quarantine vaccine step (quarantine-v2, R15)", () => {
  it.each(["en", "te"] as const)("shows the safety bullets on a catch-up's dose form (%s)", async (language) => {
    const { dialog } = await linkDuty(language, pprCatchUp);
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
    const page = document.body;
    for (const key of [
      "health.vaxGuide.step5Needle",
      "health.vaxGuide.step5Site",
      "health.vaxGuide.step5Dose",
      "health.vaxGuide.step5Sharps",
      "health.vaxGuide.step5NeedleStick",
      "health.vaxGuide.step5Live",
    ] as const) {
      expect(page.textContent ?? "", key).toContain(translate(language, key));
    }
    expect(translate(language, "health.vaxGuide.step5Live")).toMatch(
      language === "en" ? /registered vet's supervision/ : /రిజిస్టర్డ్ పశువైద్యుడి పర్యవేక్షణలోనే/,
    );
  });
});

describe("one vaccine of ET + TT is only a quarantine step's (quarantine-v2, H06-PARTIAL)", () => {
  it("still asks for both on the kidding's ET + TT duty", async () => {
    const { user, dialog } = await linkDuty("en", postKiddingEtTt);
    const tetanus = await within(dialog).findByTestId("health-component-tetanus-tt");
    expect(within(dialog).getByText(translate("en", "health.form.componentsHint"))).toBeInTheDocument();
    expect(within(dialog).queryByText(translate("en", "health.form.componentsPartialHint"))).not.toBeInTheDocument();
    await user.click(tetanus);
    expect(await within(dialog).findByTestId("health-components-required")).toHaveTextContent(
      translate("en", "health.validation.componentsBoth"),
    );
  });
});

// ---------------------------------------------------------------------------
// Verification round 2: the toast an empty close shows, from a v2 server's
// review (closes_without_dose true), says why nobody was dosed.
// ---------------------------------------------------------------------------
function leftOut(
  animalId: number,
  tag: string,
  reason: BatchDutyNotListedOut["reason"],
): { not_listed: BatchDutyNotListedOut; already_dosed: AlreadyDosedOut | null } {
  const date = reason === "ALREADY_DOSED" ? EARLIER : addDays(TODAY, 10);
  return {
    not_listed: { animal_id: animalId, animal_tag: tag, reason, component: "PPR", date },
    already_dosed:
      reason === "ALREADY_DOSED"
        ? { animal_id: animalId, animal_tag: tag, component: "PPR", date, left_out: true }
        : null,
  };
}

function feverish(animalId: number, tag: string): VaccineDeferralOut {
  return {
    animal_id: animalId, animal_tag: tag, programme: "PPR", reason: "FITNESS",
    give_from: addDays(TODAY, 7), give_from_estimated: false, stored: true, deferred_on: TODAY,
    detail: { signs: ["FEVER"] },
  } as VaccineDeferralOut;
}

function emptyClose(
  rows: { not_listed: BatchDutyNotListedOut; already_dosed: AlreadyDosedOut | null }[],
  deferred: VaccineDeferralOut[] = [],
): HealthBulkTargetPreviewOut {
  return {
    ...preview(pprCatchUp.id, [], {
      not_listed: rows.map((row) => row.not_listed),
      already_dosed: rows.flatMap((row) => (row.already_dosed === null ? [] : [row.already_dosed])),
    }),
    deferred,
    closes_without_dose: true,
  };
}

describe("an empty close's toast says why nobody was dosed (quarantine-v2, round 2)", () => {
  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
  });

  async function closeIt(language: "en" | "te", expected: MessageKey) {
    const { user, dialog } = await reviewBatchDuty(language, pprCatchUp);
    const close = await within(dialog).findByRole("button", {
      name: translate(language, "health.form.closeDutyAlreadyDosed"),
    });
    await waitFor(() => expect(close).toBeEnabled());
    await user.click(close);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: pprCatchUp.id, expected_animal_ids: [] });
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    expect(toast.success).toHaveBeenCalledWith(translate(language, expected));
  }

  it.each(["en", "te"] as const)("every goat already had it: the already-dosed toast (%s)", async (language) => {
    review = emptyClose([leftOut(5, "B9-0001", "ALREADY_DOSED"), leftOut(6, "B9-0002", "ALREADY_DOSED")]);
    await closeIt(language, "health.toast.dutyClosedAlreadyDosed");
  });

  it.each(["en", "te"] as const)(
    "one already had it, one is too young: never 'every animal already had the dose' (%s)",
    async (language) => {
      review = emptyClose([leftOut(5, "B9-0001", "ALREADY_DOSED"), leftOut(6, "B9-0002", "BELOW_AGE")]);
      await closeIt(language, "health.toast.dutyClosedNobodyDue");
    },
  );

  it.each(["en", "te"] as const)("a feverish goat is owed it later, whatever else (%s)", async (language) => {
    review = emptyClose([leftOut(5, "B9-0001", "ALREADY_DOSED")], [feverish(6, "B9-0002")]);
    await closeIt(language, "health.toast.dutyClosedDeferred");
  });
});

// ---------------------------------------------------------------------------
// Verification round 3: a one-vaccine record names only the vaccine ticked
// (H06-PARTIAL, R24 (1); register 'TT only: it counts only as tetanus').
// ---------------------------------------------------------------------------
const etBooster = task(
  505, "quarantine_et_booster",
  "[Batch #9] Day 25: ET + TT booster, 2 ml under the skin, for the goats listed (their first dose is 14 or more days old)",
  "VACCINE",
  { title_args: { batch_id: 9, day: 25, due_date: TODAY } },
);
const etFollowUp = task(
  506, "quarantine_et_follow_up",
  "[Batch #9] ET follow-up in quarantine (her last dose had no ET): B9-0001, B9-0002",
  "VACCINE",
  { title_args: { batch_id: 9, day: 26, due_date: TODAY, animal_ids: [5, 6], tags: ["B9-0001", "B9-0002"] } },
);

function useDuties(duties: TaskOut[]) {
  server.use(
    http.get("/api/tasks", () => HttpResponse.json({
      today: duties, overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json(duties.find((item) => String(item.id) === params.taskId))),
  );
}

describe("a one-vaccine record names only the vaccine ticked (quarantine-v2, round 3)", () => {
  it.each(["en", "te"] as const)(
    "the day-25 booster given as tetanus only sends tetanus as its target, never the step's ET + TT (%s)",
    async (language) => {
      useDuties([etBooster]);
      review = preview(etBooster.id, [5, 6]);
      const { user, dialog } = await linkDuty(language, etBooster);
      await waitFor(() =>
        expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
      expect(await within(dialog).findByText(translate(language, "health.form.componentsPartialHint"))).toBeInTheDocument();
      await user.click(within(dialog).getByTestId("health-component-enterotoxaemia-et"));
      expect(within(dialog).getByTestId("health-component-enterotoxaemia-et")).not.toBeChecked();
      expect(within(dialog).getByTestId("health-component-tetanus-tt")).toBeChecked();
      await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
      const confirm = await within(dialog).findByRole("button", {
        name: translate(language, "health.form.confirmForMany", { count: 2 }),
      });
      await waitFor(() => expect(confirm).toBeEnabled());
      await user.click(confirm);
      await waitFor(() => expect(posted).toHaveLength(1));
      expect(posted[0]).toMatchObject({
        task_id: etBooster.id,
        schedule_components: ["Tetanus (TT)"],
        disease_target: "Tetanus (TT)",
        expected_animal_ids: [5, 6],
      });
      expect(String(posted[0].disease_target)).not.toMatch(/Enterotoxaemia|ET \+/);
    },
  );

  it.each(["en", "te"] as const)(
    "an ET follow-up gives ET alone: no ET/TT ticks, its target is ET and no components are sent (%s)",
    async (language) => {
      useDuties([etFollowUp]);
      review = preview(etFollowUp.id, [5, 6]);
      const { user, dialog } = await reviewBatchDuty(language, etFollowUp);
      expect(within(dialog).queryByTestId("health-component-tetanus-tt")).not.toBeInTheDocument();
      expect(within(dialog).queryByTestId("health-component-enterotoxaemia-et")).not.toBeInTheDocument();
      const confirm = await within(dialog).findByRole("button", {
        name: translate(language, "health.form.confirmForMany", { count: 2 }),
      });
      await waitFor(() => expect(confirm).toBeEnabled());
      await user.click(confirm);
      await waitFor(() => expect(posted).toHaveLength(1));
      expect(posted[0]).toMatchObject({ task_id: etFollowUp.id, disease_target: "Enterotoxaemia (ET)" });
      expect(posted[0]).not.toHaveProperty("schedule_components");
    },
  );
});

// ---------------------------------------------------------------------------
// Verification round 4: the planner's goat-list ET + TT catch-ups are
// quarantine ET + TT steps too (backend PARTIAL_ET_TT_STEP_KEYS): one vaccine
// may be given, and the record then names only that one; their tags never
// decide a vaccine.
// ---------------------------------------------------------------------------
const etBoosterCatchUp = task(
  507, "quarantine_catch_up_et_booster",
  "[Batch #9] ET + TT booster catch-up in quarantine (2 ml under the skin): B9-0001, ET-5",
  "VACCINE",
  { title_args: { batch_id: 9, day: 32, due_date: TODAY, animal_ids: [5, 6], tags: ["B9-0001", "ET-5"] } },
);
const ttFollowUp = task(
  508, "quarantine_tt_follow_up",
  "[Batch #9] Tetanus (TT) follow-up in quarantine (her last dose had no tetanus): B9-0001, ET-5",
  "VACCINE",
  { title_args: { batch_id: 9, day: 5, due_date: TODAY, animal_ids: [5, 6], tags: ["B9-0001", "ET-5"] } },
);

describe("the planner's ET + TT catch-ups take one vaccine (quarantine-v2, round 4)", () => {
  it.each(["en", "te"] as const)(
    "the booster catch-up given as ET alone sends ET as its one vaccine and target (%s)",
    async (language) => {
      useDuties([etBoosterCatchUp]);
      review = preview(etBoosterCatchUp.id, [5, 6]);
      const { user, dialog } = await linkDuty(language, etBoosterCatchUp);
      await waitFor(() =>
        expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
      expect(await within(dialog).findByText(translate(language, "health.form.componentsPartialHint"))).toBeInTheDocument();
      await user.click(within(dialog).getByTestId("health-component-tetanus-tt"));
      expect(within(dialog).getByTestId("health-component-tetanus-tt")).not.toBeChecked();
      expect(within(dialog).getByTestId("health-component-enterotoxaemia-et")).toBeChecked();
      await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
      const confirm = await within(dialog).findByRole("button", {
        name: translate(language, "health.form.confirmForMany", { count: 2 }),
      });
      await waitFor(() => expect(confirm).toBeEnabled());
      await user.click(confirm);
      await waitFor(() => expect(posted).toHaveLength(1));
      expect(posted[0]).toMatchObject({
        task_id: etBoosterCatchUp.id,
        schedule_components: ["Enterotoxaemia (ET)"],
        disease_target: "Enterotoxaemia (ET)",
        expected_animal_ids: [5, 6],
      });
      expect(String(posted[0].disease_target)).not.toMatch(/Tetanus|TT/);
    },
  );

  it.each(["en", "te"] as const)(
    "a tetanus follow-up whose tags include 'ET-5' gives tetanus alone, with no ticks (%s)",
    async (language) => {
      useDuties([ttFollowUp]);
      review = preview(ttFollowUp.id, [5, 6]);
      const { user, dialog } = await reviewBatchDuty(language, ttFollowUp);
      expect(within(dialog).queryByTestId("health-component-tetanus-tt")).not.toBeInTheDocument();
      expect(within(dialog).queryByTestId("health-component-enterotoxaemia-et")).not.toBeInTheDocument();
      const confirm = await within(dialog).findByRole("button", {
        name: translate(language, "health.form.confirmForMany", { count: 2 }),
      });
      await waitFor(() => expect(confirm).toBeEnabled());
      await user.click(confirm);
      await waitFor(() => expect(posted).toHaveLength(1));
      expect(posted[0]).toMatchObject({ task_id: ttFollowUp.id, disease_target: "Tetanus (TT)" });
      expect(posted[0]).not.toHaveProperty("schedule_components");
    },
  );
});
