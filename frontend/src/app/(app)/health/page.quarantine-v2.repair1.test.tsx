/**
 * quarantine-v2 round A, repair 1 (RF-01 to RF-11): the health page closes a
 * quarantine step with no dose exactly when the server's one predicate says
 * so (closes_without_dose, INV2), whatever the reason its list needed nobody:
 *
 * - a below-age kid's day-11 PPR (BELOW_AGE), a full drench already given
 *   (FULL_COMBINATION), a kid too young for the drench (BELOW_DRENCH_AGE):
 *   'Close this duty' is enabled and posts the empty set with the step, the
 *   medicine check and the product fields block nothing, and the toast says
 *   nobody needed it today;
 * - every goat deferred (a fever): the toast says they get it later;
 * - every listed goat ticked 'not drinking': the record saves with no drench
 *   and the toast names them for tomorrow's catch-up;
 * - a review before the step's day, or with nothing left out: no close, the
 *   button stays disabled;
 * - an older server that sends no flag: the derivation it implied, the
 *   not-listed goats included.
 *
 * And (RF-06) the three four-drug drench titles carry R7's filling-udder
 * levamisole rule, in English and Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BatchDutyNotListedOut,
  HealthBulkTargetPreviewOut,
  TaskOut,
  VaccineDeferralOut,
} from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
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

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }));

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
const LATER = addDays(TODAY, 14);

function step(
  id: number,
  key: string,
  day: number,
  english: string,
  category: TaskOut["category"],
  due: string = TODAY,
  extra: Partial<TaskOut> = {},
): TaskOut {
  return {
    id, title: `[Batch #9] ${english}`, title_key: key, title_args: { batch_id: 9, day, due_date: due },
    due_date: due, status: "PENDING", category, auto_generated: true, animal_id: null,
    purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2027-03-01T00:00:00Z", created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=9`,
    ...extra,
  };
}

const ppr = step(
  601, "quarantine_ppr_vaccine", 11,
  "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises",
  "VACCINE",
);
const goatPox = step(
  602, "quarantine_goat_pox_vaccine", 11,
  "Day 11: Goat Pox vaccine (live), 1 ml under the skin on the other side of the neck, for the goats listed: males and females under 3 months",
  "VACCINE",
);
const drench = step(
  603, "quarantine_deworm", 4,
  "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel",
  "DEWORMING",
);
const fmdBooster = step(
  604, "quarantine_fmd_booster", 39,
  "Day 39: FMD booster, 1 ml deep in the neck muscle, for the goats listed (their first dose is 21 or more days old)",
  "VACCINE",
  LATER,
);
const STEPS = [ppr, goatPox, drench];
const UPCOMING = [fmdBooster];

const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
];

function preview(
  taskId: number,
  ids: number[],
  extra: {
    not_listed?: BatchDutyNotListedOut[];
    deferred?: VaccineDeferralOut[];
    closes_without_dose?: boolean;
  } = {},
): HealthBulkTargetPreviewOut {
  return {
    scope: "batch", bucket: null, purchase_batch_id: 9, task_id: taskId, round_component: null,
    target_animal_ids: ids,
    target_animals: ANIMALS.filter((animal) => ids.includes(animal.id)),
    target_animal_ages_months: ids.map(() => 10),
    target_count: ids.length, max_targets: 250, has_more: false, matching_count: null,
    target_animal_also_asked_by: [],
    already_dosed: [],
    not_listed: extra.not_listed ?? [],
    deferred: extra.deferred ?? [],
    ...(extra.closes_without_dose === undefined ? {} : { closes_without_dose: extra.closes_without_dose }),
  };
}

function belowAge(animalId: number, tag: string, component: string): BatchDutyNotListedOut {
  return { animal_id: animalId, animal_tag: tag, reason: "BELOW_AGE", component, date: addDays(TODAY, 14) };
}

function fever(animalId: number, tag: string): VaccineDeferralOut {
  return {
    animal_id: animalId, animal_tag: tag, programme: "Goat Pox", reason: "FITNESS",
    give_from: addDays(TODAY, 7), give_from_estimated: false, stored: true, deferred_on: TODAY,
    detail: { signs: ["FEVER"] },
  } as VaccineDeferralOut;
}

let review: HealthBulkTargetPreviewOut;
let posted: Record<string, unknown>[];
let medicineChecks: number;

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  medicineChecks = 0;
  vi.mocked(toast.success).mockClear();
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 3, tag_number: "G-003", name: null, current_bucket: "QUARANTINE", purchase_date: "2026-11-10" }],
      total: 1, limit: 50, offset: 0,
    })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 2 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: STEPS, overdue: [], upcoming: UPCOMING, awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([...STEPS, ...UPCOMING].find((task) => String(task.id) === params.taskId))),
    http.get("/api/health/events/et-repeat-check", () => HttpResponse.json({ gives_et: false, recent_et_doses: [] })),
    http.get("/api/health/events/drench-gap-check", () => HttpResponse.json({ applies: false, drench_vaccine_gaps: [] })),
    http.post("/api/health/events/medicine-check", () => {
      medicineChecks += 1;
      return HttpResponse.json({ cautions: [], blocking: true });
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

async function reviewStep(language: "en" | "te", task: TaskOut) {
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
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
  return { user, dialog };
}

async function closeWithNoDose(
  language: "en" | "te",
  task: TaskOut,
  toastKey: MessageKey,
  beforeClose: (dialog: HTMLElement) => void = () => {},
) {
  const { user, dialog } = await reviewStep(language, task);
  const close = await within(dialog).findByRole("button", {
    name: translate(language, "health.form.closeDutyAlreadyDosed"),
  });
  await waitFor(() => expect(close).toBeEnabled());
  beforeClose(dialog);
  await user.click(close);
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toMatchObject({ task_id: task.id, expected_animal_ids: [] });
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith(translate(language, toastKey)));
  return dialog;
}

describe("a quarantine step whose list needs nobody today closes with no dose (INV2)", () => {
  it.each(["en", "te"] as const)("RF-01/RF-02: a below-age kid's day-11 PPR (%s)", async (language) => {
    review = preview(ppr.id, [], {
      not_listed: [belowAge(5, "B9-0001", "PPR"), belowAge(6, "B9-0002", "PPR")],
      closes_without_dose: true,
    });
    await closeWithNoDose(language, ppr, "health.toast.dutyClosedNobodyDue", (dialog) => {
      // The 'not on this list today' rows, before the close.
      expect(within(dialog).getByTestId("reviewed-not-listed-5")).toHaveAttribute("data-reason", "BELOW_AGE");
      expect(within(dialog).getByTestId("reviewed-not-listed-6")).toHaveAttribute("data-reason", "BELOW_AGE");
      expect(dialog.textContent).toContain(translate(language, "health.review.notListedHeading"));
    });
  });

  it("RF-04: an older server sends no flag: the not-listed goats still close it", async () => {
    review = preview(ppr.id, [], { not_listed: [belowAge(5, "B9-0001", "PPR")] });
    await closeWithNoDose("en", ppr, "health.toast.dutyClosedNobodyDue");
  });

  it.each(["en", "te"] as const)("RF-08: every goat deferred says they get it later (%s)", async (language) => {
    review = preview(goatPox.id, [], {
      deferred: [fever(5, "B9-0001"), fever(6, "B9-0002")],
      closes_without_dose: true,
    });
    await closeWithNoDose(language, goatPox, "health.toast.dutyClosedDeferred");
    expect(toast.success).not.toHaveBeenCalledWith(translate(language, "health.toast.dutyClosedNobodyDue"));
  });

  it.each([
    ["FULL_COMBINATION", [5, 6]],
    ["BELOW_DRENCH_AGE", [5]],
  ] as const)("RF-09: an empty drench close (%s): no medicine check, no product, no block", async (reason, ids) => {
    review = preview(drench.id, [], {
      not_listed: ids.map((id) => ({
        animal_id: id, animal_tag: `B9-000${id - 4}`, reason, component: "Deworming", date: TODAY,
      })),
      closes_without_dose: true,
    });
    await closeWithNoDose("en", drench, "health.toast.dutyClosedNobodyDue");
    expect(medicineChecks).toBe(0);
    expect(posted[0]).not.toHaveProperty("product_ids");
  });
});

describe("a drench record of goats not drinking today (R10, INV2)", () => {
  it.each(["en", "te"] as const)("RF-10: every listed goat ticked 'not drinking' saves with no drench (%s)", async (language) => {
    review = preview(drench.id, [5, 6], { closes_without_dose: false });
    const { user, dialog } = await reviewStep(language, drench);
    for (const id of [5, 6]) await user.click(await within(dialog).findByTestId(`reviewed-drench-later-${id}`));
    const confirm = within(dialog).getByRole("button", {
      name: translate(language, "health.form.confirmForMany", { count: 2 }),
    });
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: drench.id, expected_animal_ids: [], drench_later_ids: [5, 6] });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        translate(language, "health.toast.drenchLaterOnly", { tags: "B9-0001, B9-0002" }),
      ),
    );
  });
});

describe("no close when the server says none (INV2)", () => {
  it("RF-03: an empty review with nothing left out keeps the button disabled", async () => {
    review = preview(ppr.id, [], { closes_without_dose: false });
    const { dialog } = await reviewStep("en", ppr);
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: /^Confirm for 0 animals/ })).toBeDisabled());
    expect(
      within(dialog).queryByRole("button", { name: translate("en", "health.form.closeDutyAlreadyDosed") }),
    ).not.toBeInTheDocument();
  });

  it("RF-11: a review before the step's day: no 'Close this duty', the button disabled", async () => {
    review = preview(fmdBooster.id, [], {
      not_listed: [
        { animal_id: 5, animal_tag: "B9-0001", reason: "BOOSTER_NOT_DUE", component: "FMD", date: null },
      ],
      closes_without_dose: false,
    });
    // A step not due yet is linked only by its deep link.
    window.history.replaceState({}, "", `/health?task_id=${fmdBooster.id}&purchase_batch_id=9`);
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: translate("en", "health.form.scopeBatch") })).toBeChecked());
    await user.click(within(dialog).getByRole("button", { name: translate("en", "health.form.reviewTargets") }));
    await within(dialog).findByTestId("reviewed-not-listed-5");
    expect(
      within(dialog).queryByRole("button", { name: translate("en", "health.form.closeDutyAlreadyDosed") }),
    ).not.toBeInTheDocument();
    const confirm = within(dialog).getByRole("button", { name: /^Confirm for 0 animals/ });
    expect(confirm).toBeDisabled();
    expect(posted).toHaveLength(0);
  });
});

describe("RF-06: the four-drug drench titles keep R7's filling-udder rule", () => {
  const RIDER = { en: "no levamisole for a doe whose udder is filling", te: "పొదుగు నిండుతున్న మేకకు లెవామిసోల్ వద్దు" };
  const titles: [string, string][] = [
    ["quarantine_deworm", "DEWORMING"],
    ["quarantine_drench_catch_up", "DEWORMING"],
    ["quarantine_redrench", "DEWORMING"],
  ];
  it.each(["en", "te"] as const)("in %s", (language) => {
    for (const [key, category] of titles) {
      const task = step(700, key, 4, "x", category as TaskOut["category"], TODAY, {
        title_args: { batch_id: 9, day: 4, due_date: TODAY, animal_ids: [5], tags: ["B9-0001"] },
      });
      expect(resolveTaskTitle(task, language), key).toContain(RIDER[language]);
    }
    expect(translate(language, "taskGen.quarantine_deworm")).toMatch(
      language === "en"
        ? /\(leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling\)$/
        : /\(యాప్ ఏ మేకకు ఏ మందు వద్దని గుర్తిస్తే అది వదిలేయండి; పొదుగు నిండుతున్న మేకకు లెవామిసోల్ వద్దు\)$/,
    );
  });
});
