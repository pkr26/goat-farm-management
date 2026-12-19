/**
 * health-07, independent tester: the record form's dosing review shows the
 * breeding-pen no-albendazole mark (a note with no gestation day: a female in
 * BREEDING who may be in kid) in the worker's language, never "day null"; a
 * live-vaccine note with no day renders nothing; and a deworming record's
 * programme select never offers the coccidiosis drench (a TREATMENT).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, PregnancyNoteOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
import { SCHEDULE_TEMPLATES, server } from "@/test/msw-server";
import { chooseEventType } from "@/test/explicit-choices";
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
const DRENCH = "Anti-coccidial drench";

function duty(id: number, key: string, day: number, english: string, category: TaskOut["category"]): TaskOut {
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
const ppr = duty(495, "quarantine_ppr_vaccine", 10, "Day 10: vaccinate PPR (live viral, SC)", "VACCINE");

const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
];

function preview(taskId: number, notes: PregnancyNoteOut[]): HealthBulkTargetPreviewOut {
  return {
    scope: "batch", bucket: null, purchase_batch_id: 9, task_id: taskId, round_component: null,
    target_animal_ids: [5, 6],
    target_animals: ANIMALS,
    target_animal_ages_months: [24, 24],
    target_count: 2, max_targets: 250, has_more: false, matching_count: null,
    target_animal_also_asked_by: [],
    already_dosed: [],
    pregnancy_notes: notes,
  };
}

function dayless(kind: PregnancyNoteOut["kind"]): PregnancyNoteOut {
  return { animal_id: 5, animal_tag: "B9-0001", gestation_day: null, kind, due_date: null };
}

let review: HealthBulkTargetPreviewOut;

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "BREEDING" }],
      total: 1, limit: 50, offset: 0,
    })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 2 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({
      templates: [
        ...SCHEDULE_TEMPLATES,
        {
          id: 13, name: DRENCH, timing_note: "Not a calendar dose", event_type: "TREATMENT",
          next_due_short_gap_days: 14, booster_round: false,
        },
      ],
    })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [deworm, ppr], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([deworm, ppr].find((task) => String(task.id) === params.taskId))),
    http.post("/api/health/events/preview", () => HttpResponse.json(review)),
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

async function reviewDuty(language: "en" | "te", task: TaskOut) {
  const { user, dialog } = await openDialog(language);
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

describe("the breeding-pen no-albendazole mark on a dosing review (health-07, independent)", () => {
  it("words a mark with no gestation day for the breeding pen, never 'day null'", async () => {
    review = preview(deworm.id, [dayless("NO_BENZIMIDAZOLE")]);
    const { dialog } = await reviewDuty("en", deworm);
    const mark = await within(dialog).findByTestId("reviewed-pregnancy-5-NO_BENZIMIDAZOLE");
    expect(mark).toHaveTextContent(en["health.review.breedingNoAlbendazole"]);
    expect(mark.textContent).not.toMatch(/null|undefined|\{day\}/);
    expect(mark.textContent).not.toContain("Pregnant (day");
    // The register's substitute and its partner drug, never fenbendazole alone.
    expect(mark.textContent).toContain("fenbendazole");
    expect(mark.textContent).toMatch(/closantel or levamisole/);
    expect(mark).toHaveAttribute("data-tone", "warning");
    expect(within(dialog).queryByTestId(/^reviewed-pregnancy-6-/)).not.toBeInTheDocument();
  });

  it("says it in Telugu", async () => {
    review = preview(deworm.id, [dayless("NO_BENZIMIDAZOLE")]);
    const { dialog } = await reviewDuty("te", deworm);
    const mark = await within(dialog).findByTestId("reviewed-pregnancy-5-NO_BENZIMIDAZOLE");
    expect(mark).toHaveTextContent(te["health.review.breedingNoAlbendazole"] ?? "missing");
    expect(mark.textContent).not.toMatch(/null|undefined|albendazole|\{day\}/);
  });

  it("renders nothing for a live-vaccine note with no gestation day", async () => {
    review = preview(ppr.id, [dayless("LIVE_VACCINE")]);
    const { dialog } = await reviewDuty("en", ppr);
    await within(dialog).findByRole("list", { name: "Reviewed target animals" });
    expect(within(dialog).queryByTestId("reviewed-pregnancy-5-LIVE_VACCINE")).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/day null/)).not.toBeInTheDocument();
  });
});

describe("the deworming record's programme select (health-07, independent)", () => {
  it("lists Deworming and never the coccidiosis drench", async () => {
    const { user, dialog } = await openDialog("en");
    await chooseEventType(user, dialog, "Deworming");
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    expect(within(dialog).queryByTestId("treatment-schedule-templates")).toBeNull();
    await user.click(within(dialog).getByLabelText("Schedule/template name"));
    expect(await screen.findByRole("option", { name: /^Deworming/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: new RegExp(DRENCH) })).toBeNull();
    expect(screen.queryByRole("option", { name: /^FMD/ })).toBeNull();
  });
});
