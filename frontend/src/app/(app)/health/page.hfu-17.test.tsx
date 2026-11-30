/**
 * hfu-17: a batch duty's review says who already had its vaccine.
 *
 * B9-0001 was added to the open Goat Pox round on the vet's order and dosed
 * there. Batch 9's day-30 Goat Pox duty then listed the whole batch with no
 * marker and could be recorded only for every animal: a second live dose, or
 * a false record. Its review now leaves B9-0001 out and says why
 * (`already_dosed`, left_out true). The day-20 ET + Tetanus duty keeps the
 * animal, because the herd's ET dose gave no tetanus, and marks its row: ask
 * the vet (left_out false). When every animal already had the vaccine, the
 * empty review closes the duty with no new record. A herd round's pen review
 * names a quarantine animal's batch duty the same way as the round panel.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { AlreadyDosedOut, HealthBulkTargetPreviewOut, RoundAskOut, TaskOut } from "@/api/generated/models";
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
    target_count: ids.length, max_targets: 250, has_more: false, matching_count: null,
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

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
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
      return HttpResponse.json([], { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function reviewDuty(language: "en" | "te", task: TaskOut) {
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

describe("the batch duty's review of animals that already had its vaccine (hfu-17)", () => {
  it("says the animal dosed through the herd round is left out, in English", async () => {
    review = preview(goatPox.id, [6, 7], [dosed(5, "B9-0001", "Goat Pox", true)]);
    const { dialog } = await reviewDuty("en", goatPox);
    const line = await within(dialog).findByTestId("reviewed-left-out-5");
    expect(line).toHaveTextContent(
      `B9-0001 already had Goat Pox on ${formatDate(DOSED_ON, "en")}: left out of this record.`,
    );
    expect(line).toHaveAttribute("data-tone", "warning");
    const list = within(dialog).getByRole("list", { name: "Reviewed target animals" });
    expect(within(list).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      expect.stringContaining("B9-0002"),
      expect.stringContaining("B9-0003"),
    ]);
    expect(within(list).queryByText(/B9-0001/)).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Confirm for 2 animals" })).toBeEnabled();
  });

  it("says it in Telugu", async () => {
    review = preview(goatPox.id, [6, 7], [dosed(5, "B9-0001", "Goat Pox", true)]);
    const { dialog } = await reviewDuty("te", goatPox);
    const line = await within(dialog).findByTestId("reviewed-left-out-5");
    expect(line).toHaveTextContent(
      fill(te["health.form.alreadyDosedLeftOut"] ?? "", {
        tag: "B9-0001",
        component: te["taskGen.programme.goat_pox"] ?? "",
        date: formatDate(DOSED_ON, "te"),
      }),
    );
    expect(line.textContent).not.toContain("already had");
  });

  it("marks the animal the ET + Tetanus duty keeps, on its own row, in both languages", async () => {
    review = preview(etTetanus.id, [5, 6, 7], [dosed(5, "B9-0001", ET, false)]);
    const { dialog } = await reviewDuty("en", etTetanus);
    const marker = await within(dialog).findByTestId("reviewed-already-dosed-5");
    expect(marker).toHaveTextContent(
      `B9-0001 already had Enterotoxaemia (ET) on ${formatDate(DOSED_ON, "en")}; this duty also gives Tetanus. `
        + "Ask the vet before dosing it.",
    );
    const list = within(dialog).getByRole("list", { name: "Reviewed target animals" });
    expect(within(list).getAllByRole("listitem")[0]).toContainElement(marker);
    expect(within(dialog).queryByTestId("reviewed-left-out-5")).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Confirm for 3 animals" })).toBeEnabled();
  });

  it("marks the kept animal in Telugu", async () => {
    review = preview(etTetanus.id, [5, 6, 7], [dosed(5, "B9-0001", ET, false)]);
    const { dialog } = await reviewDuty("te", etTetanus);
    const marker = await within(dialog).findByTestId("reviewed-already-dosed-5");
    expect(marker).toHaveTextContent(
      fill(te["health.form.alreadyDosedMarked"] ?? "", {
        tag: "B9-0001",
        component: te["taskGen.programme.et"] ?? "",
        date: formatDate(DOSED_ON, "te"),
      }),
    );
  });

  it("closes the duty with an empty record when every animal already had it", async () => {
    review = preview(goatPox.id, [], [
      dosed(5, "B9-0001", "Goat Pox", true),
      dosed(6, "B9-0002", "Goat Pox", true),
      dosed(7, "B9-0003", "Goat Pox", true),
    ]);
    const { user, dialog } = await reviewDuty("en", goatPox);
    const note = await within(dialog).findByTestId("health-already-dosed-all");
    expect(note).toHaveTextContent(
      "Every animal of this batch already had Goat Pox. Confirming closes this duty without a new "
        + "record; leave the cost empty.",
    );
    expect(within(dialog).getAllByTestId(/^reviewed-left-out-/)).toHaveLength(3);
    expect(within(dialog).queryByText("No active animals are in this reviewed target.")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Close this duty" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ scope: "batch", purchase_batch_id: 9, task_id: 501, expected_animal_ids: [] });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Duty closed: every animal already had the dose."));
  });
});

describe("a herd round's pen review names a quarantine animal's batch duty (hfu-17)", () => {
  it("uses the batch marker wording on the reviewed row", async () => {
    const batchAsk: RoundAskOut = {
      task_id: goatPox.id, title_key: goatPox.title_key, title_args: goatPox.title_args ?? {},
      title: goatPox.title, component: "Goat Pox", kind: "batch", due_date: TODAY, combined: false,
    };
    const herdRound: TaskOut = {
      ...goatPox, id: 12, title: "Goat Pox round (2025)", title_key: null, title_args: {},
      purchase_batch_id: null, auto_generated: false, action_url: null,
    };
    server.use(
      http.get("/api/tasks", () => HttpResponse.json({
        today: [herdRound], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(herdRound)),
      http.get("/api/health/rounds/12", () => HttpResponse.json({
        task_id: 12, task_status: "PENDING", initialized: true, snapshot_at: "2025-05-01T00:30:00Z",
        required_components: ["Goat Pox"], total_targets: 2, excluded_targets: 0, covered_targets: 0,
        remaining_units: 2, available_additions: 0, limit: 50, offset: 0, targets: [],
      })),
      http.post("/api/health/events/preview", () => HttpResponse.json({
        scope: "bucket", bucket: "QUARANTINE", purchase_batch_id: null, task_id: 12,
        round_component: "Goat Pox", target_animal_ids: [5],
        target_animals: [{ id: 5, tag_number: "B9-0001", name: null }],
        target_animal_ages_months: [10], target_count: 1, max_targets: 250, has_more: false,
        matching_count: 1, target_animal_also_asked_by: [[batchAsk]],
      } satisfies HealthBulkTargetPreviewOut)),
    );
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await user.click(within(dialog).getByRole("combobox", { name: "Bucket *" }));
    await user.click(await screen.findByRole("option", { name: "Quarantine" }));
    await user.click(within(dialog).getByLabelText(/Linked duty/));
    await user.click(await screen.findByRole("option", { name: /Goat Pox round/ }));
    const component = await within(dialog).findByRole("combobox", { name: "Component being recorded" });
    await user.selectOptions(component, "Goat Pox");
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const marker = await within(dialog).findByTestId("reviewed-also-asked-5");
    expect(marker).toHaveTextContent(
      `Its batch's duty “${resolveTaskTitle(batchAsk, "en")}” (due ${formatDate(TODAY, "en")}) also gives `
        + "Goat Pox: give it once. A dose recorded here leaves this animal out of that duty.",
    );
  });
});
