/**
 * hfu-17 independent verification: the batch duty's review on the health
 * page. Aimed past the implementer's cases: the record sends exactly the
 * reviewed set without the left-out animal; an ET + Tetanus review where
 * every animal is marked never offers "Close this duty"; the all-dosed close
 * in Telugu (note, button, toast); and the server's refusal of a cost on that
 * empty record reads in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { AlreadyDosedOut, HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { farmToday, formatDate } from "@/lib/format";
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
const ET = "Enterotoxaemia (ET)";
const DOSED_ON = "2025-05-03";
const NOTHING_LEFT =
  "Every animal of this batch already had this dose: nothing new is recorded, so leave the cost and the suspected-disease box empty";

function duty(id: number, key: string, day: number, english: string): TaskOut {
  return {
    id, title: `[Batch #9] ${english}`, title_key: key, title_args: { batch_id: 9, day, due_date: TODAY },
    due_date: TODAY, status: "PENDING", category: "VACCINE", auto_generated: true, animal_id: null,
    purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2026-01-01T00:00:00Z", created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=9`,
  };
}

const goatPox = duty(501, "quarantine_goat_pox_vaccine", 30, "Day 30: vaccinate Goat Pox (live viral, SC)");
const etTetanus = duty(499, "quarantine_et_tetanus_vaccine", 20, "Day 20: vaccinate ET + Tetanus (toxoid, SC)");

const ANIMALS = [
  { id: 5, tag_number: "B9-0001", name: null },
  { id: 6, tag_number: "B9-0002", name: null },
  { id: 7, tag_number: "B9-0003", name: null },
];

function preview(taskId: number, ids: number[], alreadyDosed: AlreadyDosedOut[]): HealthBulkTargetPreviewOut {
  return {
    scope: "batch", bucket: null, purchase_batch_id: 9, task_id: taskId, round_component: null,
    target_animal_ids: ids,
    target_animals: ANIMALS.filter((animal) => ids.includes(animal.id)),
    target_animal_ages_months: ids.map(() => 10),
    target_count: ids.length, max_targets: 1000, has_more: false, matching_count: null,
    target_animal_also_asked_by: [],
    already_dosed: alreadyDosed,
  };
}

function dosed(animalId: number, tag: string, component: string, leftOut: boolean): AlreadyDosedOut {
  return { animal_id: animalId, animal_tag: tag, component, date: DOSED_ON, left_out: leftOut };
}

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

let review: HealthBulkTargetPreviewOut;
let posted: Record<string, unknown>[];
let answer: () => Response;

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  answer = () => HttpResponse.json([], { status: 201 });
  vi.mocked(toast.success).mockClear();
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 3 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [goatPox, etTetanus], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([goatPox, etTetanus].find((task) => String(task.id) === params.taskId))),
    http.post("/api/health/events/preview", () => HttpResponse.json(review)),
    http.post("/api/health/events", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return answer();
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openDuty(language: "en" | "te", task: TaskOut) {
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
  return { user, dialog };
}

async function reviewTargets(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, language: "en" | "te") {
  await user.click(within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }));
}

describe("the batch duty record after its review (hfu-17)", () => {
  it("sends exactly the reviewed set, without the animal left out", async () => {
    review = preview(goatPox.id, [6, 7], [dosed(5, "B9-0001", "Goat Pox", true)]);
    const { user, dialog } = await openDuty("en", goatPox);
    await reviewTargets(user, dialog, "en");
    await within(dialog).findByTestId("reviewed-left-out-5");
    expect(within(dialog).queryByTestId("health-already-dosed-all")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Close this duty" })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 2 animals" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ scope: "batch", purchase_batch_id: 9, task_id: 501 });
    expect(posted[0].expected_animal_ids).toEqual([6, 7]);
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    expect(toast.success).not.toHaveBeenCalledWith("Duty closed: every animal already had the dose.");
  });

  it("never offers to close an ET + Tetanus duty when every animal is only marked", async () => {
    review = preview(etTetanus.id, [5, 6, 7], [
      dosed(5, "B9-0001", ET, false),
      dosed(6, "B9-0002", ET, false),
      dosed(7, "B9-0003", ET, false),
    ]);
    const { user, dialog } = await openDuty("en", etTetanus);
    await reviewTargets(user, dialog, "en");
    expect(await within(dialog).findAllByTestId(/^reviewed-already-dosed-/)).toHaveLength(3);
    expect(within(dialog).queryAllByTestId(/^reviewed-left-out-/)).toHaveLength(0);
    expect(within(dialog).queryByTestId("health-already-dosed-all")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Close this duty" })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 3 animals" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0].expected_animal_ids).toEqual([5, 6, 7]);
  });
});

describe("the all-dosed close in Telugu (hfu-17)", () => {
  it("says it, labels the button and toasts in Telugu", async () => {
    review = preview(goatPox.id, [], [
      dosed(5, "B9-0001", "Goat Pox", true),
      dosed(6, "B9-0002", "Goat Pox", true),
    ]);
    const { user, dialog } = await openDuty("te", goatPox);
    await reviewTargets(user, dialog, "te");
    const note = await within(dialog).findByTestId("health-already-dosed-all");
    expect(note).toHaveTextContent(
      fill(te["health.form.alreadyDosedAll"] ?? "", { component: te["taskGen.programme.goat_pox"] ?? "" }),
    );
    expect(note.textContent).not.toMatch(/Every animal|Goat Pox\b(?! )/);
    const lines = within(dialog).getAllByTestId(/^reviewed-left-out-/);
    expect(lines.map((line) => line.textContent)).toEqual([
      fill(te["health.form.alreadyDosedLeftOut"] ?? "", {
        tag: "B9-0001", component: te["taskGen.programme.goat_pox"] ?? "", date: formatDate(DOSED_ON, "te"),
      }),
      fill(te["health.form.alreadyDosedLeftOut"] ?? "", {
        tag: "B9-0002", component: te["taskGen.programme.goat_pox"] ?? "", date: formatDate(DOSED_ON, "te"),
      }),
    ]);
    await user.click(within(dialog).getByRole("button", { name: te["health.form.closeDutyAlreadyDosed"] ?? "" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0].expected_animal_ids).toEqual([]);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(te["health.toast.dutyClosedAlreadyDosed"] ?? ""));
  });

  it("explains the server's refusal of a cost on the empty record in Telugu", async () => {
    review = preview(goatPox.id, [], [dosed(5, "B9-0001", "Goat Pox", true)]);
    answer = () => HttpResponse.json({ detail: NOTHING_LEFT, code: "VALIDATION_ERROR" }, { status: 422 });
    const { user, dialog } = await openDuty("te", goatPox);
    await user.type(within(dialog).getByLabelText(te["health.form.costLabel"] ?? ""), "450");
    await reviewTargets(user, dialog, "te");
    await within(dialog).findByTestId("health-already-dosed-all");
    await user.click(within(dialog).getByRole("button", { name: te["health.form.closeDutyAlreadyDosed"] ?? "" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ cost: 450, expected_animal_ids: [] });
    await waitFor(() => expect(dialog).toHaveTextContent(te["serverErrors.nothingLeftToRecord"] ?? ""));
    expect(dialog.textContent).not.toContain(NOTHING_LEFT);
    expect(toast.success).not.toHaveBeenCalled();
  });
});
