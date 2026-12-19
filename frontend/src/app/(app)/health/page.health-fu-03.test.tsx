/**
 * health-fu-03: a doe bought in kid on her batch's quarantine duties.
 *
 * The batch duty's review (and a herd deworming round's pen review) now
 * marks a pregnant doe: no albendazole below gestation day 45, ask the vet
 * before the day-10 PPR and day-30 Goat Pox live vaccines, and one ET dose
 * where her pre-kidding ET + TT meets the batch's day-20 ET + Tetanus. A
 * listed animal with an ET dose within 14 days, and a record the server
 * refused for it, wait for "The vet ordered another ET dose".
 *
 * Riders: closing a duty every animal already had shows no per-dose boxes
 * and no "0 active animals", and is disabled before the duty's due date; a
 * batch duty's review carries the form's date.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  AlreadyDosedOut,
  EtDoseOut,
  HealthBulkTargetPreviewOut,
  PregnancyNoteOut,
  TaskOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { toast } from "@/lib/toast";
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
const YESTERDAY = addDays(TODAY, -1);
const PRE_KIDDING_DUE = addDays(TODAY, 1);

function duty(
  id: number,
  key: string,
  day: number,
  english: string,
  category: TaskOut["category"] = "VACCINE",
): TaskOut {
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

const deworm = duty(
  490, "quarantine_deworm", 4, "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC", "DEWORMING",
);
const ppr = duty(495, "quarantine_ppr_vaccine", 10, "Day 10: vaccinate PPR (live viral, SC)");
const etTetanus = duty(499, "quarantine_et_tetanus_vaccine", 20, "Day 20: vaccinate ET + Tetanus (toxoid, SC)");
const goatPox = duty(501, "quarantine_goat_pox_vaccine", 30, "Day 30: vaccinate Goat Pox (live viral, SC)");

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

function note(kind: PregnancyNoteOut["kind"], day: number, due: string | null = null): PregnancyNoteOut {
  return { animal_id: 5, animal_tag: "B9-0001", gestation_day: day, kind, due_date: due };
}

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

let review: HealthBulkTargetPreviewOut;
let previewBodies: Record<string, unknown>[];
let posted: Record<string, unknown>[];
let respond: (body: Record<string, unknown>) => Response | undefined;

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  previewBodies = [];
  posted = [];
  respond = () => undefined;
  vi.mocked(toast.success).mockClear();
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
      today: [deworm, ppr, etTetanus, goatPox], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([deworm, ppr, etTetanus, goatPox].find((task) => String(task.id) === params.taskId))),
    http.post("/api/health/events/preview", async ({ request }) => {
      previewBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(review);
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

async function linkDuty(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, language: "en" | "te", task: TaskOut) {
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
}

async function reviewDuty(language: "en" | "te", task: TaskOut) {
  const { user, dialog } = await openDialog(language);
  await linkDuty(user, dialog, language, task);
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
  return { user, dialog };
}

describe("a pregnant doe's marks on her batch duty's review (health-fu-03)", () => {
  it("marks the doe below gestation day 45 on the day-4 deworming, and not her mate", async () => {
    review = preview(deworm.id, [5, 6], { pregnancy_notes: [note("NO_BENZIMIDAZOLE", 33)] });
    const { dialog } = await reviewDuty("en", deworm);
    const mark = await within(dialog).findByTestId("reviewed-pregnancy-5-NO_BENZIMIDAZOLE");
    // health-07 (register H07-VALUES): the register's substitute, never a
    // bare "ask the vet".
    expect(mark).toHaveTextContent(
      "Pregnant (day 33): no albendazole for this doe. Give fenbendazole in its place, always "
        + "with the farm's second dewormer (closantel or levamisole); never fenbendazole alone.",
    );
    expect(mark).toHaveAttribute("data-tone", "warning");
    const list = within(dialog).getByRole("list", { name: "Reviewed target animals" });
    expect(within(list).getAllByRole("listitem")[0]).toContainElement(mark);
    expect(within(dialog).queryByTestId(/^reviewed-pregnancy-6-/)).not.toBeInTheDocument();
    // Nobody is left out for it: the vet decides.
    expect(within(dialog).getByRole("button", { name: "Confirm for 2 animals" })).toBeEnabled();
  });

  it("says it in Telugu", async () => {
    review = preview(deworm.id, [5, 6], { pregnancy_notes: [note("NO_BENZIMIDAZOLE", 33)] });
    const { dialog } = await reviewDuty("te", deworm);
    const mark = await within(dialog).findByTestId("reviewed-pregnancy-5-NO_BENZIMIDAZOLE");
    expect(mark).toHaveTextContent(fill(te["health.review.pregnantNoBenzimidazole"] ?? "", { day: 33 }));
    expect(mark.textContent).toContain("ఆల్బెండజోల్ వద్దు");
    expect(mark.textContent).not.toContain("albendazole");
  });

  it("asks for the vet before a live vaccine, in both languages", async () => {
    review = preview(ppr.id, [5, 6], { pregnancy_notes: [note("LIVE_VACCINE", 53)] });
    const { dialog } = await reviewDuty("en", ppr);
    expect(await within(dialog).findByTestId("reviewed-pregnancy-5-LIVE_VACCINE")).toHaveTextContent(
      "Pregnant (day 53): ask the vet before this live vaccine.",
    );
  });

  it("asks for the vet before a live vaccine in Telugu", async () => {
    review = preview(goatPox.id, [5, 6], { pregnancy_notes: [note("LIVE_VACCINE", 53)] });
    const { dialog } = await reviewDuty("te", goatPox);
    expect(await within(dialog).findByTestId("reviewed-pregnancy-5-LIVE_VACCINE")).toHaveTextContent(
      fill(te["health.review.pregnantLiveVaccine"] ?? "", { day: 53 }),
    );
  });

  it("names her pre-kidding ET + TT on the ET + Tetanus review", async () => {
    review = preview(etTetanus.id, [5, 6], {
      pregnancy_notes: [note("PRE_KIDDING_ET", 109, PRE_KIDDING_DUE)],
    });
    const { dialog } = await reviewDuty("en", etTetanus);
    expect(await within(dialog).findByTestId("reviewed-pregnancy-5-PRE_KIDDING_ET")).toHaveTextContent(
      `Pregnant: her pre-kidding ET + TT is due on ${formatDate(PRE_KIDDING_DUE, "en")}. `
        + "Give one ET dose, record it once, and ask the vet which.",
    );
    // No ET dose yet: no tick asked for.
    expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument();
  });

  it("names it in Telugu", async () => {
    review = preview(etTetanus.id, [5, 6], {
      pregnancy_notes: [note("PRE_KIDDING_ET", 109, PRE_KIDDING_DUE)],
    });
    const { dialog } = await reviewDuty("te", etTetanus);
    expect(await within(dialog).findByTestId("reviewed-pregnancy-5-PRE_KIDDING_ET")).toHaveTextContent(
      fill(te["health.review.preKiddingEtOverlap"] ?? "", { date: formatDate(PRE_KIDDING_DUE, "te") }),
    );
  });

  it("marks a pre-kidding dose she had and waits for the vet's word before a second ET dose", async () => {
    const hadIt: AlreadyDosedOut = {
      animal_id: 5, animal_tag: "B9-0001", component: "ET + TT pre-kidding", date: YESTERDAY, left_out: false,
    };
    const recent: EtDoseOut = { animal_id: 5, animal_tag: "B9-0001", date: YESTERDAY };
    review = preview(etTetanus.id, [5, 6], { already_dosed: [hadIt], recent_et_doses: [recent] });
    const { user, dialog } = await reviewDuty("en", etTetanus);
    expect(await within(dialog).findByTestId("reviewed-had-pre-kidding-5")).toHaveTextContent(
      `Had pre-kidding ET + TT on ${formatDate(YESTERDAY, "en")}`,
    );
    // Not the herd-ET wording of hfu-17.
    expect(within(dialog).queryByTestId("reviewed-already-dosed-5")).not.toBeInTheDocument();
    expect(within(dialog).getByTestId("reviewed-recent-et-5")).toHaveTextContent(
      `Had an ET dose on ${formatDate(YESTERDAY, "en")}: no second ET dose unless the vet orders it.`,
    );
    const confirm = within(dialog).getByRole("button", { name: "Confirm for 2 animals" });
    expect(confirm).toBeDisabled();
    expect(confirm).toHaveAttribute("aria-describedby", "et-repeat-ack-label et-repeat-given-label");
    await user.click(confirm);
    expect(posted).toEqual([]);

    await user.click(within(dialog).getByRole("checkbox", { name: "The vet ordered another ET dose" }));
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "batch", task_id: etTetanus.id, expected_animal_ids: [5, 6], et_repeat_acknowledged: true,
    });
  });

  it("marks them in Telugu", async () => {
    const hadIt: AlreadyDosedOut = {
      animal_id: 5, animal_tag: "B9-0001", component: "ET + TT pre-kidding", date: YESTERDAY, left_out: false,
    };
    review = preview(etTetanus.id, [5, 6], {
      already_dosed: [hadIt],
      recent_et_doses: [{ animal_id: 5, animal_tag: "B9-0001", date: YESTERDAY }],
    });
    const { dialog } = await reviewDuty("te", etTetanus);
    expect(await within(dialog).findByTestId("reviewed-had-pre-kidding-5")).toHaveTextContent(
      fill(te["health.review.hadPreKiddingEt"] ?? "", { date: formatDate(YESTERDAY, "te") }),
    );
    expect(within(dialog).getByTestId("reviewed-recent-et-5")).toHaveTextContent(
      fill(te["health.review.recentEt"] ?? "", { date: formatDate(YESTERDAY, "te") }),
    );
    expect(
      within(dialog).getByRole("checkbox", { name: te["health.form.etRepeatAck"] ?? "" }),
    ).not.toBeChecked();
  });
});

describe("a second ET dose the server refuses (health-fu-03)", () => {
  async function openAnimalDialog() {
    const { user, dialog } = await openDialog("en");
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Animal *" }));
    await user.click(await screen.findByRole("option", { name: /G-003/ }));
    return { user, dialog };
  }

  it("shows the vet's box and saves again only once it is ticked", async () => {
    respond = (body) =>
      body.et_repeat_acknowledged === true
        ? undefined
        : HttpResponse.json(
            {
              detail: `Already had an ET dose within 14 days of this date: G-003 on ${YESTERDAY}. `
                + "Record it again with et_repeat_acknowledged only if the vet ordered another dose",
              code: "LIFECYCLE_CONFLICT",
              reason: "ET_REPEAT",
              params: { tags: ["G-003"], dates: [YESTERDAY], more: 0 },
            },
            { status: 409 },
          );
    const { user, dialog } = await openAnimalDialog();
    fireEvent.change(within(dialog).getByLabelText("Product name"), { target: { value: "Raksha ET" } });
    expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      `Not saved: G-003 had an ET dose on ${formatDate(YESTERDAY)}. Tick a box below: the vet ordered another, or it was already given.`,
    );
    const box = await within(dialog).findByRole("checkbox", { name: "The vet ordered another ET dose" });
    const save = within(dialog).getByRole("button", { name: "Retry save" });
    expect(save).toBeDisabled();

    await user.click(box);
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(2));
    expect(posted[1]).toMatchObject({ animal_id: 3, et_repeat_acknowledged: true });
  });

  it("asks again for another record", async () => {
    respond = () =>
      HttpResponse.json(
        {
          detail: "refused",
          code: "LIFECYCLE_CONFLICT",
          reason: "ET_REPEAT",
          params: { tags: ["G-003", "G-004"], dates: [YESTERDAY, TODAY], more: 2 },
        },
        { status: 409 },
      );
    const { user, dialog } = await openAnimalDialog();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Not saved: these animals had an ET dose within 14 days of this date: "
        + `G-003 (${formatDate(YESTERDAY)}), G-004 (${formatDate(TODAY)}), …. `
        + "Tick a box below: the vet ordered another, or it was already given.",
    );
    await user.click(await within(dialog).findByRole("checkbox", { name: "The vet ordered another ET dose" }));
    // Another date is another record: the box asks again, unticked.
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: YESTERDAY } });
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument());
  });
});

describe("closing a batch duty every animal already had (health-fu-03 riders)", () => {
  function allDosed(): HealthBulkTargetPreviewOut {
    return preview(goatPox.id, [], {
      already_dosed: [
        { animal_id: 5, animal_tag: "B9-0001", component: "Goat Pox", date: YESTERDAY, left_out: true },
        { animal_id: 6, animal_tag: "B9-0002", component: "Goat Pox", date: YESTERDAY, left_out: true },
      ],
    });
  }

  it("shows no per-dose boxes and no '0 active animals', and sends none of them", async () => {
    review = allDosed();
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", goatPox);
    fireEvent.change(within(dialog).getByLabelText("Notes"), { target: { value: "Typed before the review" } });
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    expect(await within(dialog).findByTestId("health-close-saves-nothing")).toHaveTextContent(
      "Nothing typed below is saved: this only closes the duty.",
    );
    expect(within(dialog).queryByTestId("health-reviewed-snapshot")).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/0 active animals/)).not.toBeInTheDocument();
    for (const label of ["Next due date", "Notes"]) {
      expect(within(dialog).getByLabelText(label)).toBeDisabled();
    }
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    for (const label of ["Product lot/batch", "Withdrawal until"]) {
      expect(within(dialog).getByLabelText(label)).toBeDisabled();
    }
    await user.click(within(dialog).getByRole("button", { name: "Close this duty" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      expected_animal_ids: [], notes: null, next_due_date: null, product_lot: null, withdrawal_until: null,
    });
  });

  it("closes nothing dated before the duty is due", async () => {
    review = allDosed();
    const { user, dialog } = await openDialog("en");
    await linkDuty(user, dialog, "en", goatPox);
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: YESTERDAY } });
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const close = await within(dialog).findByRole("button", { name: "Close this duty" });
    expect(close).toBeDisabled();
    expect(close.getAttribute("aria-describedby")).toContain("duty-not-due-hint");
    expect(within(dialog).getByTestId("health-duty-not-due")).toHaveTextContent(
      `Duty #${goatPox.id} is not due until ${formatDate(TODAY)}`,
    );
    await user.click(close);
    expect(posted).toEqual([]);
  });
});

describe("a batch duty's review is made for the form's date (health-fu-03 rider)", () => {
  it("sends the date box and reviews again when it changes", async () => {
    review = preview(goatPox.id, [5, 6]);
    const { user, dialog } = await reviewDuty("en", goatPox);
    expect(await within(dialog).findByRole("button", { name: "Confirm for 2 animals" })).toBeEnabled();
    expect(previewBodies).toEqual([
      { scope: "batch", purchase_batch_id: 9, task_id: goatPox.id, event_date: TODAY },
    ]);
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: YESTERDAY } });
    const again = await within(dialog).findByRole("button", { name: "Review target animals" });
    await user.click(again);
    await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });
    expect(previewBodies[1]).toEqual({
      scope: "batch", purchase_batch_id: 9, task_id: goatPox.id, event_date: YESTERDAY,
    });
  });
});
