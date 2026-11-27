/**
 * hfu-04 independent verification of the pen review's "also asked by" rows.
 *
 * The implementer pinned the English row on a two-animal set. These cases
 * pin the Telugu crew's row (Telugu round title, Telugu vaccine name, no
 * English sentence), several asks on one row, the index alignment when the
 * marked animal is not the first one, and an older server that sends no
 * markers at all.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, RoundAskOut, TaskOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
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

type User = ReturnType<typeof userEvent.setup>;
type Language = "en" | "te";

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

const kidsTask: TaskOut = {
  id: 12, title: "Kids' 3-month round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-01-01T00:00:00Z", created_by_id: null, action_url: null,
};

const herdFmd: RoundAskOut = {
  task_id: 40,
  title_key: "fmd_vaccination_round",
  title_args: { month: "September", year: 2025 },
  title: "FMD vaccination round (September 2025)",
  component: "FMD",
};

const augustKids: RoundAskOut = {
  task_id: 41,
  title_key: "young_stock_first_dose_round",
  title_args: {
    components: ["FMD", "PPR", "Goat Pox"], age_months: 3, month: "August", year: 2025,
    due_date: "2025-08-01",
  },
  title: "Kids' first vaccinations at 3 months (August 2025): FMD, PPR, Goat Pox",
  component: "FMD",
};

function previewWith(markers: RoundAskOut[][] | undefined): HealthBulkTargetPreviewOut {
  const preview: HealthBulkTargetPreviewOut = {
    scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: 12,
    round_component: "FMD",
    target_animal_ids: [5, 6, 7],
    target_animals: [
      { id: 5, tag_number: "KID-AUG", name: null },
      { id: 6, tag_number: "KID-APR", name: null },
      { id: 7, tag_number: "KID-JUN", name: null },
    ],
    target_animal_ages_months: [3, 7, 4],
    target_count: 3, max_targets: 250, has_more: false, matching_count: 3,
  };
  if (markers !== undefined) preview.target_animal_also_asked_by = markers;
  return preview;
}

function serve(preview: HealthBulkTargetPreviewOut) {
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.post("/api/health/events/preview", () => HttpResponse.json(preview)),
    http.get("/api/health/rounds/12", () => HttpResponse.json({
      task_id: 12, task_status: "PENDING", initialized: true,
      snapshot_at: "2025-09-01T00:30:00Z", required_components: ["FMD", "PPR", "Goat Pox"],
      total_targets: 3, excluded_targets: 0, covered_targets: 0,
      remaining_units: 9, available_additions: 0, limit: 50, offset: 0,
      targets: [],
    })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [kidsTask], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", () => HttpResponse.json(kidsTask)),
  );
}

function label(language: Language, key: keyof typeof en): string {
  return language === "te" ? (te[key] ?? en[key]) : en[key];
}

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function reviewPen(language: Language): Promise<HTMLElement> {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await screen.findByText(label(language, "health.log.title"));
  await user.click(await screen.findByRole("button", { name: label(language, "health.addEvent") }));
  const dialog = await screen.findByRole("dialog", { name: label(language, "health.form.title") });
  await user.click(within(dialog).getByRole("radio", { name: label(language, "health.form.scopeBucket") }));
  await pickOption(
    user,
    within(dialog).getByRole("combobox", { name: label(language, "health.form.bucketLabel") }),
    enumLabel("bucket", "MALE_KIDS", language),
  );
  await pickOption(
    user,
    within(dialog).getByLabelText(new RegExp(label(language, "health.form.linkedDutyLabel"))),
    /Kids' 3-month round/,
  );
  fireEvent.change(
    await within(dialog).findByRole("combobox", { name: label(language, "health.round.component") }),
    { target: { value: "FMD" } },
  );
  await user.click(within(dialog).getByRole("button", { name: label(language, "health.form.reviewTargets") }));
  await within(dialog).findByRole("list", { name: label(language, "health.form.reviewedListLabel") });
  return dialog;
}

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("HealthPage pen review also-asked rows (hfu-04 independent)", () => {
  it("marks only the second animal's row, with one line per other round, in English", async () => {
    serve(previewWith([[], [augustKids, herdFmd], []]));
    const dialog = await reviewPen("en");
    expect(within(dialog).queryByTestId("reviewed-also-asked-5")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("reviewed-also-asked-7")).not.toBeInTheDocument();
    const marker = within(dialog).getByTestId("reviewed-also-asked-6");
    const items = within(within(dialog).getByRole("list", { name: en["health.form.reviewedListLabel"] }))
      .getAllByRole("listitem");
    expect(items[1]).toHaveTextContent("KID-APR");
    expect(items[1]).toContainElement(marker);
    expect(marker).toHaveTextContent(
      `Also on “${resolveTaskTitle(augustKids, "en")}” for FMD: give it once, record it in either round.`,
    );
    expect(marker).toHaveTextContent(
      `Also on “${resolveTaskTitle(herdFmd, "en")}” for FMD: give it once, record it in either round.`,
    );
  });

  it("says it in Telugu with the round's Telugu title and the Telugu vaccine name", async () => {
    serve(previewWith([[], [herdFmd], []]));
    const dialog = await reviewPen("te");
    const marker = await within(dialog).findByTestId("reviewed-also-asked-6");
    await waitFor(() => expect(marker).toHaveTextContent(resolveTaskTitle(herdFmd, "te")));
    expect(marker).toHaveTextContent(te["taskGen.programme.fmd"] ?? "--");
    expect(marker).toHaveTextContent("ఒక్కసారే వేయండి");
    expect(marker.textContent).not.toContain("Also on");
    expect(marker.textContent).not.toContain(resolveTaskTitle(herdFmd, "en"));
  });

  it("an older server that sends no markers still lists every reviewed animal", async () => {
    serve(previewWith(undefined));
    const dialog = await reviewPen("en");
    const items = within(within(dialog).getByRole("list", { name: en["health.form.reviewedListLabel"] }))
      .getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(within(dialog).queryByTestId(/^reviewed-also-asked-/)).not.toBeInTheDocument();
  });
});
