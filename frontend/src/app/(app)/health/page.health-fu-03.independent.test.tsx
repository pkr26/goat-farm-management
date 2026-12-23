/**
 * health-fu-03, independent tests of the health form (written by the
 * cluster's independent tester; the implementer's own are in
 * page.health-fu-03.test.tsx).
 *
 * They aim at what those leave alone:
 * - the vet's ET tick belongs to one review: a new review (another date)
 *   asks again, and only a ticked review sends et_repeat_acknowledged;
 * - a batch duty the server refuses for a second ET dose that its review
 *   could not see (a dose recorded meanwhile) asks for the tick and sends it;
 * - the riders in Telugu: closing a duty every animal already had says
 *   nothing typed is saved, and a close dated before the due date is
 *   disabled;
 * - the boxes a close disables come back, with what was typed, once the
 *   review is gone;
 * - a mark kind from a newer server renders nothing, and no other mark is
 *   lost for it.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthBulkTargetPreviewOut,
  PregnancyNoteOut,
  TaskOut,
} from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { toast } from "@/lib/toast";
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
const YESTERDAY = addDays(TODAY, -1);
const FIVE_DAYS_AGO = addDays(TODAY, -5);

function duty(
  id: number,
  key: string,
  day: number,
  english: string,
  dueDate: string = TODAY,
  category: TaskOut["category"] = "VACCINE",
): TaskOut {
  return {
    id, title: `[Batch #9] ${english}`, title_key: key, title_args: { batch_id: 9, day, due_date: dueDate },
    due_date: dueDate, status: "PENDING", category, auto_generated: true, animal_id: null,
    purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2026-01-01T00:00:00Z", created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=9`,
  };
}

const deworm = duty(
  490, "quarantine_deworm", 4, "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC", TODAY, "DEWORMING",
);
const etTetanus = duty(499, "quarantine_et_tetanus_vaccine", 20, "Day 20: vaccinate ET + Tetanus (toxoid, SC)");
const goatPox = duty(501, "quarantine_goat_pox_vaccine", 30, "Day 30: vaccinate Goat Pox (live viral, SC)");
const fmd = duty(505, "quarantine_fmd_vaccine", 40, "Day 40: vaccinate FMD (inactivated, SC)");

const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
];

function preview(
  taskId: number,
  ids: number[],
  extra: Partial<HealthBulkTargetPreviewOut> = {},
): HealthBulkTargetPreviewOut {
  return {
    scope: "batch", bucket: null, purchase_batch_id: 9, task_id: taskId, round_component: null,
    target_animal_ids: ids,
    target_animals: ANIMALS.filter((animal) => ids.includes(animal.id)),
    target_animal_ages_months: ids.map(() => 24),
    target_count: ids.length, max_targets: 250, has_more: false, matching_count: null,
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

let reviews: HealthBulkTargetPreviewOut[];
let previewBodies: Record<string, unknown>[];
let posted: Record<string, unknown>[];
let respond: (body: Record<string, unknown>) => Response | undefined;

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  reviews = [];
  previewBodies = [];
  posted = [];
  respond = () => undefined;
  vi.mocked(toast.success).mockClear();
  const tasks = [deworm, etTetanus, goatPox, fmd];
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
      today: tasks, overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json(tasks.find((task) => String(task.id) === params.taskId))),
    http.post("/api/health/events/preview", async ({ request }) => {
      previewBodies.push((await request.json()) as Record<string, unknown>);
      // Each review answers the next queued body; the last one repeats.
      const body = reviews.length > 1 ? reviews.shift() : reviews[0];
      return HttpResponse.json(body);
    }),
    http.post("/api/health/events", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posted.push(body);
      const custom = respond(body);
      if (custom !== undefined) return custom;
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
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
}

const etDose = { animal_id: 5, animal_tag: "B9-0001", date: FIVE_DAYS_AGO };

describe("the vet's ET tick belongs to one review (health-fu-03)", () => {
  it("asks again after the date changes, and sends the flag only when ticked for the current review", async () => {
    reviews = [
      preview(etTetanus.id, [5, 6], { recent_et_doses: [etDose] }),
      preview(etTetanus.id, [5, 6], { recent_et_doses: [etDose] }),
    ];
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", etTetanus);
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const box = await within(dialog).findByRole("checkbox", { name: "The vet ordered another ET dose" });
    await user.click(box);
    expect(box).toBeChecked();

    // Another date: the review is cleared, and the next one asks again.
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: YESTERDAY } });
    await user.click(await within(dialog).findByRole("button", { name: "Review target animals" }));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });
    const again = within(dialog).getByRole("checkbox", { name: "The vet ordered another ET dose" });
    expect(again).not.toBeChecked();
    expect(confirm).toBeDisabled();
    await user.click(confirm);
    expect(posted).toEqual([]);
    expect(previewBodies.map((body) => body.event_date)).toEqual([TODAY, YESTERDAY]);

    await user.click(again);
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      task_id: etTetanus.id, date: YESTERDAY, expected_animal_ids: [5, 6], et_repeat_acknowledged: true,
    });
  });

  it("sends no flag for a review that lists no recent ET dose", async () => {
    reviews = [preview(etTetanus.id, [5, 6])];
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", etTetanus);
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });
    expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument();
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
  });
});

describe("a batch duty refused for an ET dose its review could not see (health-fu-03)", () => {
  it("asks for the vet's tick, reviews again and sends it", async () => {
    // The first review saw no ET dose; one was recorded before the save.
    reviews = [preview(etTetanus.id, [5, 6]), preview(etTetanus.id, [5, 6])];
    respond = (body) =>
      body.et_repeat_acknowledged === true
        ? undefined
        : HttpResponse.json(
            {
              detail: `Already had an ET dose within 14 days of this date: B9-0001 on ${YESTERDAY}. `
                + "Record it again with et_repeat_acknowledged only if the vet ordered another dose",
              code: "LIFECYCLE_CONFLICT",
              reason: "ET_REPEAT",
              params: { tags: ["B9-0001"], dates: [YESTERDAY], more: 0 },
            },
            { status: 409 },
          );
    const { user, dialog } = await openDialog("te");
    await linkDuty(user, dialog, "te", etTetanus);
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));
    const confirmName = translate("te", "health.form.confirmForMany", { count: 2 });
    await user.click(await within(dialog).findByRole("button", { name: confirmName }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      fill(te["serverErrors.etRepeat"] ?? "", { tag: "B9-0001", date: formatDate(YESTERDAY) }),
    );
    const box = await within(dialog).findByRole("checkbox", { name: te["health.form.etRepeatAck"] ?? "" });
    await user.click(box);
    // The refused set is reviewed again before it is saved.
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));
    await user.click(await within(dialog).findByRole("button", { name: confirmName }));
    await waitFor(() => expect(posted).toHaveLength(2));
    expect(posted[1]).toMatchObject({
      task_id: etTetanus.id, expected_animal_ids: [5, 6], et_repeat_acknowledged: true,
    });
  });
});

describe("closing a duty every animal already had, in Telugu (health-fu-03 riders)", () => {
  function allDosed(task: TaskOut, component: string): HealthBulkTargetPreviewOut {
    return preview(task.id, [], {
      already_dosed: [
        { animal_id: 5, animal_tag: "B9-0001", component, date: YESTERDAY, left_out: true },
        { animal_id: 6, animal_tag: "B9-0002", component, date: YESTERDAY, left_out: true },
      ],
    });
  }

  it("says nothing typed is saved, and disables the close before the due date", async () => {
    reviews = [allDosed(goatPox, "Goat Pox")];
    const { user, dialog } = await openDialog("te");
    await linkDuty(user, dialog, "te", goatPox);
    // Dated the day before the duty is due: too early to close it.
    fireEvent.change(within(dialog).getByLabelText(translate("te", "health.form.dateLabel")), {
      target: { value: YESTERDAY },
    });
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));
    expect(await within(dialog).findByTestId("health-close-saves-nothing")).toHaveTextContent(
      te["health.form.closeSavesNothing"] ?? "",
    );
    expect(within(dialog).queryByTestId("health-reviewed-snapshot")).not.toBeInTheDocument();
    const close = within(dialog).getByRole("button", {
      name: translate("te", "health.form.closeDutyAlreadyDosed"),
    });
    expect(close).toBeDisabled();
    expect(within(dialog).getByTestId("health-duty-not-due")).toHaveTextContent(
      fill(te["health.form.dutyNotDue"] ?? "", { id: goatPox.id, date: formatDate(TODAY) }),
    );
    await user.click(close);
    expect(posted).toEqual([]);
  });

  it("gives the boxes back, with what was typed, once the review is gone", async () => {
    reviews = [allDosed(fmd, "FMD"), preview(fmd.id, [5, 6])];
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", fmd);
    fireEvent.change(within(dialog).getByLabelText("Notes"), { target: { value: "Lot from the camp" } });
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByTestId("health-close-saves-nothing");
    expect(within(dialog).getByLabelText("Notes")).toBeDisabled();
    expect(within(dialog).getByLabelText("Next due date")).toBeDisabled();
    // Another date clears the review: nothing is being closed any more.
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: YESTERDAY } });
    await waitFor(() => expect(within(dialog).getByLabelText("Notes")).toBeEnabled());
    expect(within(dialog).getByLabelText("Notes")).toHaveValue("Lot from the camp");
    expect(within(dialog).getByLabelText("Next due date")).toBeEnabled();
    expect(within(dialog).queryByTestId("health-close-saves-nothing")).not.toBeInTheDocument();
  });
});

describe("a mark the client does not know (health-fu-03)", () => {
  it("renders nothing for it, and keeps the marks it knows", async () => {
    const unknown = {
      animal_id: 5, animal_tag: "B9-0001", gestation_day: 30, kind: "SOMETHING_NEW", due_date: null,
    } as unknown as PregnancyNoteOut;
    const known: PregnancyNoteOut = {
      animal_id: 6, animal_tag: "B9-0002", gestation_day: 40, kind: "NO_BENZIMIDAZOLE", due_date: null,
    };
    reviews = [preview(deworm.id, [5, 6], { pregnancy_notes: [unknown, known] })];
    const { user, dialog } = await openDialog("te");
    await linkDuty(user, dialog, "te", deworm);
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));
    const mark = await within(dialog).findByTestId("reviewed-pregnancy-6-NO_BENZIMIDAZOLE");
    expect(mark).toHaveTextContent(fill(te["health.review.pregnantNoBenzimidazole"] ?? "", { day: 40 }));
    expect(within(dialog).queryByTestId(/^reviewed-pregnancy-5-/)).not.toBeInTheDocument();
    expect(
      within(dialog).getByRole("button", { name: translate("te", "health.form.confirmForMany", { count: 2 }) }),
    ).toBeEnabled();
  });
});

/* ------------------------------------------------------------------------
 * Round 2: a herd round's pen review (bucket scope), not a batch duty.
 * ---------------------------------------------------------------------- */

const ET = "Enterotoxaemia (ET)";
const HS = "Haemorrhagic Septicaemia (HS)";

function herdDuty(id: number, english: string, category: TaskOut["category"]): TaskOut {
  return {
    ...duty(id, "", 0, english, TODAY, category),
    title: english, title_key: null, title_args: {}, purchase_batch_id: null, action_url: null,
  };
}

const etHsRound = herdDuty(610, "ET + HS pre-monsoon round (test)", "VACCINE");
const dewormRound = herdDuty(620, "Deworming round (test)", "DEWORMING");

const PEN = [
  { id: 5, tag_number: "D-0005", name: null },
  { id: 6, tag_number: "D-0006", name: null },
];

function penReview(
  taskId: number,
  component: string,
  extra: Partial<HealthBulkTargetPreviewOut> = {},
): HealthBulkTargetPreviewOut {
  return {
    scope: "bucket", bucket: "FOUNDATION", purchase_batch_id: null, task_id: taskId,
    round_component: component,
    target_animal_ids: [5, 6], target_animals: PEN, target_animal_ages_months: [30, 30],
    target_count: 2, max_targets: 250, has_more: false, matching_count: 2,
    target_animal_also_asked_by: [[], []], already_dosed: [],
    ...extra,
  };
}

describe("a herd round's pen review (health-fu-03, round 2)", () => {
  let penReviews: Record<string, HealthBulkTargetPreviewOut>;

  beforeEach(() => {
    penReviews = {};
    const tasks = [etHsRound, dewormRound];
    server.use(
      http.get("/api/tasks", () => HttpResponse.json({
        today: tasks, overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", ({ params }) =>
        HttpResponse.json(tasks.find((task) => String(task.id) === params.taskId))),
      http.get("/api/health/rounds/:taskId", ({ params }) => {
        const etHs = params.taskId === String(etHsRound.id);
        return HttpResponse.json({
          task_id: Number(params.taskId), task_status: "PENDING", initialized: true,
          snapshot_at: "2026-05-01T00:30:00Z",
          required_components: etHs ? [ET, HS] : ["Deworming"],
          total_targets: 2, excluded_targets: 0, covered_targets: 0,
          remaining_units: etHs ? 4 : 2, available_additions: 0, limit: 50, offset: 0,
          targets: [],
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        previewBodies.push(body);
        return HttpResponse.json(penReviews[String(body.round_component)]);
      }),
    );
  });

  async function openPenRound(language: "en" | "te", task: TaskOut, component: string) {
    const { user, dialog } = await openDialog(language);
    await user.click(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBucket") }));
    await user.click(within(dialog).getByRole("combobox", { name: translate(language, "health.form.bucketLabel") }));
    await user.click(await screen.findByRole("option", { name: enumLabel("bucket", "FOUNDATION", language) }));
    await user.click(within(dialog).getByLabelText(new RegExp(translate(language, "health.form.linkedDutyLabel"))));
    const title = resolveTaskTitle(task, language);
    const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
    expect(option, title).toBeDefined();
    await user.click(option as HTMLElement);
    const select = await within(dialog).findByRole("combobox", { name: translate(language, "health.round.component") });
    fireEvent.change(select, { target: { value: component } });
    return { user, dialog, select };
  }

  it("names the doe with a recent ET dose in Telugu, waits for the vet's tick, and keeps it off the HS record", async () => {
    penReviews = {
      [ET]: penReview(etHsRound.id, ET, {
        recent_et_doses: [{ animal_id: 5, animal_tag: "D-0005", date: FIVE_DAYS_AGO }],
      }),
      [HS]: penReview(etHsRound.id, HS),
    };
    const { user, dialog, select } = await openPenRound("te", etHsRound, ET);
    const reviewName = translate("te", "health.form.reviewTargets");
    const confirmName = translate("te", "health.form.confirmForMany", { count: 2 });
    await user.click(within(dialog).getByRole("button", { name: reviewName }));

    const mark = await within(dialog).findByTestId("reviewed-recent-et-5");
    expect(mark).toHaveTextContent(fill(te["health.review.recentEt"] ?? "", { date: formatDate(FIVE_DAYS_AGO, "te") }));
    expect(mark).toHaveAttribute("data-tone", "warning");
    expect(mark.textContent).not.toContain("Had an ET dose");
    expect(within(dialog).queryByTestId("reviewed-recent-et-6")).not.toBeInTheDocument();
    const box = within(dialog).getByRole("checkbox", { name: te["health.form.etRepeatAck"] ?? "" });
    const confirm = within(dialog).getByRole("button", { name: confirmName });
    expect(confirm).toBeDisabled();
    await user.click(box);
    expect(confirm).toBeEnabled();

    // The vet's word was about the ET: the HS component is reviewed afresh
    // and recorded without it.
    fireEvent.change(select, { target: { value: HS } });
    await user.click(within(dialog).getByRole("button", { name: reviewName }));
    await waitFor(() => expect(within(dialog).queryByTestId("reviewed-recent-et-5")).not.toBeInTheDocument());
    expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument();
    await user.click(await within(dialog).findByRole("button", { name: confirmName }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: etHsRound.id, disease_target: HS, expected_animal_ids: [5, 6] });
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
    expect(previewBodies.map((body) => body.round_component)).toEqual([ET, HS]);
    // A pen review sends no event_date (it applies to a batch duty only).
    expect(previewBodies.every((body) => !("event_date" in body))).toBe(true);
  });

  it("sends the vet's tick with the ET record it was given for", async () => {
    penReviews = {
      [ET]: penReview(etHsRound.id, ET, {
        recent_et_doses: [{ animal_id: 6, animal_tag: "D-0006", date: YESTERDAY }],
      }),
    };
    const { user, dialog } = await openPenRound("en", etHsRound, ET);
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    expect(await within(dialog).findByTestId("reviewed-recent-et-6")).toHaveTextContent(
      `Had an ET dose on ${formatDate(YESTERDAY, "en")}: no second ET dose unless the vet orders it.`,
    );
    await user.click(within(dialog).getByRole("checkbox", { name: "The vet ordered another ET dose" }));
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 2 animals" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      task_id: etHsRound.id, disease_target: ET, expected_animal_ids: [5, 6], et_repeat_acknowledged: true,
    });
  });

  it("marks an early-pregnant doe on a herd deworming round's pen review, in Telugu, and leaves nobody out", async () => {
    penReviews = {
      Deworming: penReview(dewormRound.id, "Deworming", {
        pregnancy_notes: [
          { animal_id: 6, animal_tag: "D-0006", gestation_day: 40, kind: "NO_BENZIMIDAZOLE", due_date: null },
        ],
      }),
    };
    const { user, dialog } = await openPenRound("te", dewormRound, "Deworming");
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));
    const mark = await within(dialog).findByTestId("reviewed-pregnancy-6-NO_BENZIMIDAZOLE");
    expect(mark).toHaveTextContent(fill(te["health.review.pregnantNoBenzimidazole"] ?? "", { day: 40 }));
    expect(mark).toHaveAttribute("role", "note");
    expect(mark.textContent).not.toContain("albendazole");
    expect(within(dialog).queryByTestId(/^reviewed-pregnancy-5-/)).not.toBeInTheDocument();
    const list = within(dialog).getByRole("list", { name: translate("te", "health.form.reviewedListLabel") });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    expect(within(list).getAllByRole("listitem")[1]).toContainElement(mark);
    const confirm = within(dialog).getByRole("button", { name: translate("te", "health.form.confirmForMany", { count: 2 }) });
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: dewormRound.id, expected_animal_ids: [5, 6] });
  });
});

/* ------------------------------------------------------------------------
 * Round 3: one kept animal carrying every ET mark at once.
 * ---------------------------------------------------------------------- */

describe("a doe kept on the ET + Tetanus review with every ET mark (health-fu-03, round 3)", () => {
  const TEN_DAYS_AGO = addDays(TODAY, -10);
  const IN_TEN_DAYS = addDays(TODAY, 10);

  function everyMark(): HealthBulkTargetPreviewOut {
    return preview(etTetanus.id, [5, 6], {
      already_dosed: [
        // hfu-17: a herd round's ET dose (kept for the tetanus) ...
        { animal_id: 5, animal_tag: "B9-0001", component: "Enterotoxaemia (ET)", date: TEN_DAYS_AGO, left_out: false },
        // ... and health-fu-03: her pre-kidding ET + TT since arrival.
        { animal_id: 5, animal_tag: "B9-0001", component: "ET + TT pre-kidding", date: FIVE_DAYS_AGO, left_out: false },
      ],
      pregnancy_notes: [
        { animal_id: 5, animal_tag: "B9-0001", gestation_day: 118, kind: "PRE_KIDDING_ET", due_date: IN_TEN_DAYS },
      ],
      recent_et_doses: [{ animal_id: 5, animal_tag: "B9-0001", date: FIVE_DAYS_AGO }],
    });
  }

  it("shows both earlier doses, the overlap and the recent dose in Telugu, and waits for the vet's tick", async () => {
    reviews = [everyMark()];
    const { user, dialog } = await openDialog("te");
    await linkDuty(user, dialog, "te", etTetanus);
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));

    const hadPreKidding = await within(dialog).findByTestId("reviewed-had-pre-kidding-5");
    expect(hadPreKidding).toHaveTextContent(
      fill(te["health.review.hadPreKiddingEt"] ?? "", { date: formatDate(FIVE_DAYS_AGO, "te") }),
    );
    // The herd ET mark (hfu-17) is not lost to the second earlier dose.
    const herdEt = within(dialog).getByTestId("reviewed-already-dosed-5");
    expect(herdEt).toHaveTextContent(formatDate(TEN_DAYS_AGO, "te"));
    expect(within(dialog).getByTestId("reviewed-pregnancy-5-PRE_KIDDING_ET")).toHaveTextContent(
      fill(te["health.review.preKiddingEtOverlap"] ?? "", { date: formatDate(IN_TEN_DAYS, "te") }),
    );
    expect(within(dialog).getByTestId("reviewed-recent-et-5")).toHaveTextContent(
      fill(te["health.review.recentEt"] ?? "", { date: formatDate(FIVE_DAYS_AGO, "te") }),
    );
    // Every mark sits on her row, none on her mate's.
    const list = within(dialog).getByRole("list", { name: translate("te", "health.form.reviewedListLabel") });
    const [her, mate] = within(list).getAllByRole("listitem");
    for (const id of [
      "reviewed-had-pre-kidding-5", "reviewed-already-dosed-5", "reviewed-pregnancy-5-PRE_KIDDING_ET",
      "reviewed-recent-et-5",
    ]) {
      expect(her).toContainElement(within(dialog).getByTestId(id));
    }
    expect(mate.querySelectorAll("[data-tone='warning']")).toHaveLength(0);

    const confirm = within(dialog).getByRole("button", { name: translate("te", "health.form.confirmForMany", { count: 2 }) });
    expect(confirm).toBeDisabled();
    await user.click(confirm);
    expect(posted).toEqual([]);
    await user.click(within(dialog).getByRole("checkbox", { name: te["health.form.etRepeatAck"] ?? "" }));
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      task_id: etTetanus.id, expected_animal_ids: [5, 6], et_repeat_acknowledged: true,
    });
  });

  it("words the same marks in English", async () => {
    reviews = [everyMark()];
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", etTetanus);
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    expect(await within(dialog).findByTestId("reviewed-had-pre-kidding-5")).toHaveTextContent(
      `Had pre-kidding ET + TT on ${formatDate(FIVE_DAYS_AGO, "en")}`,
    );
    expect(within(dialog).getByTestId("reviewed-pregnancy-5-PRE_KIDDING_ET")).toHaveTextContent(
      `Pregnant: her pre-kidding ET + TT is due on ${formatDate(IN_TEN_DAYS, "en")}. `
        + "Give one ET dose, record it once, and ask the vet which.",
    );
    expect(within(dialog).getByTestId("reviewed-already-dosed-5")).toBeInTheDocument();
  });
});

describe("one doe's pre-kidding dose and the ET check (health-fu-03, round 4)", () => {
  const preKidding: TaskOut = {
    id: 620, title: "Pre-kidding ET+TT vaccine: G-003", title_key: "pre_kidding_vaccine",
    title_args: { tag: "G-003", due_date: TODAY, recent_et_dose: FIVE_DAYS_AGO },
    due_date: TODAY, status: "PENDING", category: "VACCINE", auto_generated: true, animal_id: 3,
    purchase_batch_id: null, breeding_record_id: 41, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2026-01-01T00:00:00Z", created_by_id: null,
    action_url: "/health/new?task_id=620&animal_id=3",
  };
  const refusal = HttpResponse.json(
    {
      detail: `Already had an ET dose within 14 days of this date: G-003 on ${FIVE_DAYS_AGO}. `
        + "Record it again with et_repeat_acknowledged only if the vet ordered another dose",
      code: "LIFECYCLE_CONFLICT",
      reason: "ET_REPEAT",
      params: { tags: ["G-003"], dates: [FIVE_DAYS_AGO], more: 0 },
    },
    { status: 409 },
  );
  let checkStatus: number;
  let checked: number;

  beforeEach(() => {
    checkStatus = 200;
    checked = 0;
    const tasks = [preKidding];
    server.use(
      http.get("/api/tasks", () => HttpResponse.json({
        today: tasks, overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(preKidding)),
      http.get("/api/health/events/et-repeat-check", () => {
        checked += 1;
        return checkStatus === 200
          ? HttpResponse.json({
              gives_et: true,
              recent_et_doses: [{ animal_id: 3, animal_tag: "G-003", date: FIVE_DAYS_AGO }],
            })
          : HttpResponse.json({ detail: "Internal Server Error" }, { status: checkStatus });
      }),
    );
  });

  async function linkHerDuty(language: "en" | "te") {
    const { user, dialog } = await openDialog(language);
    await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
    const title = resolveTaskTitle(preKidding, language);
    const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
    expect(option, title).toBeDefined();
    await user.click(option as HTMLElement);
    return { user, dialog };
  }

  it("names her dose in Telugu before Save, and saves a dose already given with that answer alone", async () => {
    const { user, dialog } = await linkHerDuty("te");
    expect(await within(dialog).findByTestId("health-et-check-3")).toHaveTextContent(
      fill(te["health.review.recentEt"] ?? "", { date: formatDate(FIVE_DAYS_AGO, "te") }),
    );
    const save = within(dialog).getByRole("button", { name: translate("te", "health.form.save") });
    expect(save).toBeDisabled();
    const given = within(dialog).getByRole("checkbox", { name: te["health.form.etRepeatGiven"] ?? "" });
    const ordered = within(dialog).getByRole("checkbox", { name: te["health.form.etRepeatAck"] ?? "" });
    await user.click(given);
    expect(given).toBeChecked();
    expect(ordered).not.toBeChecked();
    // Unticking the answer waits again: no record goes without one.
    await user.click(given);
    expect(given).not.toBeChecked();
    expect(save).toBeDisabled();
    await user.click(save);
    expect(posted).toEqual([]);
    await user.click(given);
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal", animal_id: 3, task_id: preKidding.id, et_repeat_already_given: true,
    });
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
  });

  it("when the check fails, still saves nothing unanswered: the refusal offers both answers and the honest one saves", async () => {
    checkStatus = 500;
    respond = (body) =>
      body.et_repeat_already_given === true || body.et_repeat_acknowledged === true ? undefined : refusal;
    const { user, dialog } = await linkHerDuty("en");
    await waitFor(() => expect(checked).toBeGreaterThan(0));
    expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument();
    const save = within(dialog).getByRole("button", { name: "Save event" });
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
    expect(posted[0]).not.toHaveProperty("et_repeat_already_given");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      `Not saved: G-003 had an ET dose on ${formatDate(FIVE_DAYS_AGO)}. `
        + "Tick a box below: the vet ordered another, or it was already given.",
    );
    const given = await within(dialog).findByRole("checkbox", {
      name: "Already given, not on the vet's order: save it and ask the vet to check",
    });
    expect(within(dialog).getByRole("checkbox", { name: "The vet ordered another ET dose" })).not.toBeChecked();
    await user.click(given);
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(2));
    expect(posted[1]).toMatchObject({ animal_id: 3, task_id: preKidding.id, et_repeat_already_given: true });
    expect(posted[1]).not.toHaveProperty("et_repeat_acknowledged");
  });
});

describe("a batch review's honest answer (health-fu-03, round 4)", () => {
  it("sends et_repeat_already_given, not the vet's order, for the review it was ticked on (Telugu)", async () => {
    reviews = [preview(etTetanus.id, [5, 6], { recent_et_doses: [etDose] })];
    const { user, dialog } = await openDialog("te");
    await linkDuty(user, dialog, "te", etTetanus);
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));
    const confirm = await within(dialog).findByRole("button", {
      name: translate("te", "health.form.confirmForMany", { count: 2 }),
    });
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: te["health.form.etRepeatGiven"] ?? "" }));
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      task_id: etTetanus.id, expected_animal_ids: [5, 6], et_repeat_already_given: true,
    });
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
  });
});
