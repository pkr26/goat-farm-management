/**
 * quarantine-v2 round A, repair 3 (H06-PARTIAL): a one-vaccine record on a
 * quarantine ET + TT step counts for the vaccine ticked and no other. When
 * the crew picks the combined ET + TT vial from the farm's list and unticks
 * one vaccine, the server refuses the record (services/health.py
 * SCHEDULE_COMPONENTS_PRODUCT_DETAIL): the vial gives both. The health page
 * says so in the crew's language, in the dialog, and keeps the form so they
 * tick both or pick the vial of the one vaccine given. The sentence is in the
 * native-review packet.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, MedicineProductOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type TFn } from "@/lib/i18n";
import { NATIVE_REVIEW_FLAGS, NATIVE_REVIEW_REFUSAL_KEYS, NEW_QV2_REPAIR3, reviewSections } from "@/lib/i18n/review-packet";
import te from "@/lib/i18n/te";
import { SCHEDULE_COMPONENTS_PRODUCT_DETAIL, mapServerError } from "@/lib/server-error-phrases";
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
const ET = "Enterotoxaemia (ET)";
const TT = "Tetanus (TT)";
const TE = te as Readonly<Record<string, string>>;
const KEY = "serverErrors.oneVaccineProduct";

const etDose1: TaskOut = {
  id: 491, title: "[Batch #9] Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling as the drench",
  title_key: "quarantine_et_dose1", title_args: { batch_id: 9, day: 4, due_date: TODAY },
  due_date: TODAY, status: "PENDING", category: "VACCINE", auto_generated: true, animal_id: null,
  purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
  recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
  verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
  skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
  created_at: "2027-03-01T00:00:00Z", created_by_id: null,
  action_url: "/health/new?task_id=491&purchase_batch_id=9",
};

/** The combined vial on the farm's list: it gives ET and tetanus. */
const COMBINED: MedicineProductOut = {
  id: 21, name: "Raksha ET + TT", kind: "VACCINE", route: "SC", ingredients: [],
  programmes: [ET, TT], archived: false, substances: [], classes: [], hold: null,
  label_longest_exceeds_hold: false,
};

const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
];

const REVIEW: HealthBulkTargetPreviewOut = {
  scope: "batch", bucket: null, purchase_batch_id: 9, task_id: etDose1.id, round_component: null,
  target_animal_ids: [5, 6], target_animals: ANIMALS, target_animal_ages_months: [10, 10],
  target_count: 2, max_targets: 250, has_more: false, matching_count: null,
  target_animal_also_asked_by: [], already_dosed: [], not_listed: [],
};

let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 2 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/health/medicines", () =>
      HttpResponse.json({
        products: [COMBINED], substances: [], rules: { default_withdrawal_days: 28 }, pairs: [],
        scours_pair_alternatives: [],
      })),
    http.post("/api/health/events/medicine-check", () =>
      HttpResponse.json({
        applies: false, dose_day_matters: false, alternatives: [], cautions: [], doses: [], notes: [],
        pairs: [], rows: [],
      })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [etDose1], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", () => HttpResponse.json(etDose1)),
    http.get("/api/health/events/et-repeat-check", () => HttpResponse.json({ gives_et: false, recent_et_doses: [] })),
    http.get("/api/health/events/drench-gap-check", () => HttpResponse.json({ applies: false, drench_vaccine_gaps: [] })),
    http.post("/api/health/events/preview", () => HttpResponse.json(REVIEW)),
    http.post("/api/health/events", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(
        { detail: SCHEDULE_COMPONENTS_PRODUCT_DETAIL, code: "VALIDATION_ERROR" },
        { status: 422 },
      );
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** Link the day-4 ET + TT step, pick the combined vial, untick tetanus,
 *  review the batch and confirm. */
async function recordEtAloneWithTheCombinedVial(language: "en" | "te") {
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
  const title = resolveTaskTitle(etDose1, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  await waitFor(() =>
    expect(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBatch") })).toBeChecked());
  await user.click(await within(dialog).findByTestId(`medicine-product-${COMBINED.id}`));
  await user.click(await within(dialog).findByTestId("health-component-tetanus-tt"));
  expect(within(dialog).getByTestId("health-component-tetanus-tt")).not.toBeChecked();
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
  const confirmLabel = translate(language, "health.form.confirmForMany", { count: 2 });
  const confirm = await within(dialog).findByRole("button", {
    name: (name) => name.startsWith(confirmLabel),
  });
  await waitFor(() => expect(confirm).toBeEnabled());
  await user.click(confirm);
  await waitFor(() => expect(posted).toHaveLength(1));
  return { dialog };
}

describe("a one-vaccine ET + TT record with the combined vial picked (quarantine-v2 repair 3)", () => {
  it("sends the vial with the one vaccine ticked, and says the refusal in English", async () => {
    const { dialog } = await recordEtAloneWithTheCombinedVial("en");
    expect(posted[0]).toMatchObject({
      task_id: etDose1.id,
      product_ids: [COMBINED.id],
      schedule_components: [ET],
      disease_target: ET,
    });
    await waitFor(() =>
      expect(
        within(dialog)
          .getAllByRole("alert")
          .some((alert) => (alert.textContent ?? "").includes(translate("en", KEY))),
      ).toBe(true),
    );
    // The dialog stays open with the form, so the crew can tick both or
    // pick the vial of the one vaccine given.
    expect(screen.getByRole("dialog")).toBe(dialog);
  });

  it("says the refusal in Telugu", async () => {
    const { dialog } = await recordEtAloneWithTheCombinedVial("te");
    await waitFor(() =>
      expect(
        within(dialog)
          .getAllByRole("alert")
          .some((alert) => (alert.textContent ?? "").includes(TE[KEY] ?? "")),
      ).toBe(true),
    );
  });
});

describe("the refusal's sentence", () => {
  it("maps the server's detail to the catalog sentence in both languages", () => {
    const en: TFn = (key, vars) => translate("en", key, vars);
    const teT: TFn = (key, vars) => translate("te", key, vars);
    expect(mapServerError(en, SCHEDULE_COMPONENTS_PRODUCT_DETAIL, 422, "VALIDATION_ERROR")).toBe(
      translate("en", KEY),
    );
    expect(mapServerError(teT, SCHEDULE_COMPONENTS_PRODUCT_DETAIL, 422, "VALIDATION_ERROR")).toBe(TE[KEY]);
    expect(translate("en", KEY)).toContain("tick both vaccines");
    expect(TE[KEY]).toContain("రెండు టీకాలకూ టిక్ పెట్టండి");
    expect(TE[KEY]).toContain("ఆ టీకా ఒక్కటే ఉన్న సీసాను");
  });

  it("is in the native-review packet once, with its Telugu and a repair-3 flag", () => {
    const rows = reviewSections()
      .flatMap((section) => section.rows)
      .filter((row) => row.key === KEY);
    expect(rows).toHaveLength(1);
    expect(rows[0]!.te).toBe(TE[KEY]);
    expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((key) => key === KEY)).toHaveLength(1);
    const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === KEY);
    expect(flags).toHaveLength(1);
    expect(flags[0]!.note).toContain(NEW_QV2_REPAIR3);
    expect(TE[KEY]).toContain(flags[0]!.watch ?? "");
  });
});
