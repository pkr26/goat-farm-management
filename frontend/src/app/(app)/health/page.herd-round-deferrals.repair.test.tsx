/**
 * herd-round-deferrals-and-spacing repair 1 on the health page (RI4): a
 * VACCINE herd round's linked pen review is judged on the writer's day: it
 * sends event_date when the record's date is not today (and dosed_on with
 * it when the dose was given later), every change re-reviews, and a review
 * answered after the date box changed is not shown. A worm check's review
 * and a same-day review keep their old body. The review's left-out goats
 * read in the crew's words, apart from the goats to dose, with the
 * 'Vaccinated anyway' tick. The tablet's Record link (returnTo=/worker)
 * shows a vet the guide and the round's Not-fit panel with its open marks.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, HealthRoundOut, TaskOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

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

type Body = Record<string, unknown>;
const TODAY = farmToday();

function roundTask(id: number, title: string, key: string | null): TaskOut {
  return {
    id, title, title_key: key, title_args: { due_date: TODAY }, due_date: TODAY,
    status: "PENDING", category: id === 13 ? "DEWORMING" : "VACCINE", auto_generated: true,
    animal_id: null, purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
    assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
    completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
    skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
    rejected_at: null, created_at: "2026-11-01T00:00:00Z", created_by_id: null, action_url: null,
  };
}

const fmdRound = roundTask(12, "Herd FMD round", null);
const wormRound = roundTask(13, "Herd worm check", "owner_worm_round");

function progress(task: TaskOut, components: string[]): HealthRoundOut {
  return {
    task_id: task.id, task_status: "PENDING", initialized: true, snapshot_at: `${TODAY}T00:30:00Z`,
    required_components: components, total_targets: 3, excluded_targets: 0, covered_targets: 0,
    remaining_units: 3, available_additions: 0, quarantine_animals: 0, quarantine_joins_on_release: true,
    young_stock_animals: 0, young_stock_gap_components: [], young_stock_min_age_months: null,
    combined_targets: [], targets: [], limit: 50, offset: 0,
  };
}

let previewBodies: Body[];
let recordBodies: Body[];
let holdPreview: Promise<void> | null;
let deferred: HealthBulkTargetPreviewOut["deferred"];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  previewBodies = [];
  recordBodies = [];
  holdPreview = null;
  deferred = [];
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.post("/api/health/events", async ({ request }) => {
      recordBodies.push((await request.json()) as Body);
      return HttpResponse.json([], { status: 201 });
    }),
    http.post("/api/health/events/preview", async ({ request }) => {
      const target = (await request.json()) as Body;
      previewBodies.push(target);
      if (holdPreview !== null) await holdPreview;
      const ids = [1, 2, 3].filter((id) => !(deferred ?? []).some((item) => item.animal_id === id));
      const out: HealthBulkTargetPreviewOut = {
        scope: "bucket", bucket: "BREEDING", purchase_batch_id: null,
        task_id: (target.task_id as number | undefined) ?? null,
        round_component: (target.round_component ?? null) as string | null,
        target_animal_ids: ids,
        target_animals: ids.map((id) => ({ id, tag_number: `D-${id}`, name: null })),
        target_animal_ages_months: ids.map(() => 24),
        target_count: ids.length, max_targets: 250, has_more: false, matching_count: ids.length,
        deferred,
      };
      return HttpResponse.json(out);
    }),
    http.get("/api/health/rounds/12", () => HttpResponse.json(progress(fmdRound, ["FMD"]))),
    http.get("/api/health/rounds/13", () => HttpResponse.json(progress(wormRound, ["Deworming"]))),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [fmdRound, wormRound], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([fmdRound, wormRound].find((task) => String(task.id) === params.taskId))),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  window.history.replaceState({}, "", "/health");
});

type User = ReturnType<typeof userEvent.setup>;

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function openRound(user: User, type: "Vaccination" | "Deworming", task: RegExp, component: string) {
  renderWithProviders(<HealthPage />);
  await screen.findByText("Event log");
  await user.click(await screen.findByRole("button", { name: "Add event" }));
  const dialog = await screen.findByRole("dialog", { name: "Add health event" });
  await chooseEventType(user, dialog, type);
  await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
  await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
  await pickOption(user, within(dialog).getByLabelText(/Linked duty/), task);
  fireEvent.change(
    await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
    { target: { value: component } },
  );
  return dialog;
}

function setDate(dialog: HTMLElement, iso: string) {
  fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: iso } });
}

/** Review (or, after a change, re-review: the stale review's Confirm reads
 *  the pen again instead of saving). */
async function review(user: User, dialog: HTMLElement) {
  const before = previewBodies.length;
  const button = within(dialog).getByRole("button", {
    name: /^(Review target animals|Confirm for \d+ animals?)$/,
  });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  await waitFor(() => expect(previewBodies.length).toBeGreaterThan(before));
}

describe("a VACCINE herd round's review judges the writer's day (repair 1, RI4)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F3-DOSE-DAY
  it("sends the record's date, then its dose day, and keeps a same-day body unchanged", async () => {
    // The medicine check asks a backdated vaccination's dose day.
    server.use(http.post("/api/health/events/medicine-check", () => HttpResponse.json({
      applies: true, dose_day_matters: true, alternatives: [], cautions: [], doses: [], notes: [],
      pairs: [], rows: [], prescription: null, tick_check: null, tick_drug: null,
    })));
    const user = userEvent.setup();
    const dialog = await openRound(user, "Vaccination", /Herd FMD round/, "FMD");
    await review(user, dialog);
    expect(previewBodies.at(-1)).not.toHaveProperty("event_date");
    expect(previewBodies.at(-1)).not.toHaveProperty("dosed_on");
    const earlier = addDays(TODAY, -3);
    setDate(dialog, earlier);
    // A backdated dose asks its dose day first (medicine-register I24):
    // given on the record's date, then given today.
    await user.click(await within(dialog).findByTestId("medicine-dose-day-record"));
    await review(user, dialog);
    await waitFor(() => expect(previewBodies.at(-1)).toMatchObject({ event_date: earlier }));
    expect(previewBodies.at(-1)).not.toHaveProperty("dosed_on");
    await user.click(within(dialog).getByTestId("medicine-dose-day-today"));
    await review(user, dialog);
    await waitFor(() =>
      expect(previewBodies.at(-1)).toMatchObject({ event_date: earlier, dosed_on: TODAY }));
    await user.click(within(dialog).getByTestId("medicine-dose-day-record"));
    await review(user, dialog);
    await waitFor(() => expect(previewBodies.at(-1)).not.toHaveProperty("dosed_on"));
    setDate(dialog, TODAY);
    await review(user, dialog);
    await waitFor(() => expect(previewBodies.at(-1)).not.toHaveProperty("event_date"));
    expect(previewBodies.at(-1)).not.toHaveProperty("dosed_on");
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F3-DOSE-DAY
  it("does not show a review answered after the date box changed", async () => {
    const user = userEvent.setup();
    const dialog = await openRound(user, "Vaccination", /Herd FMD round/, "FMD");
    let release: () => void = () => {};
    holdPreview = new Promise<void>((resolve) => { release = resolve; });
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await waitFor(() => expect(previewBodies).toHaveLength(1));
    setDate(dialog, addDays(TODAY, -2));
    release();
    holdPreview = null;
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(within(dialog).queryByRole("button", { name: /^Confirm for \d+ animals?$/ })).not.toBeInTheDocument();
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F3-DEWORM-BODY
  it("keeps a backdated worm check's review body as it was", async () => {
    const user = userEvent.setup();
    const dialog = await openRound(user, "Deworming", /Herd worm check/, "Deworming");
    setDate(dialog, addDays(TODAY, -3));
    await review(user, dialog);
    const body = previewBodies.at(-1) as Body;
    expect(body).not.toHaveProperty("event_date");
    expect(body).not.toHaveProperty("dosed_on");
    expect(Object.keys(body).sort()).toEqual(
      ["allow_partial", "bucket", "round_component", "scope", "task_id"],
    );
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F3-HERD-REVIEW
  it("lists the left-out goats apart and records a ticked one as given anyway", async () => {
    deferred = [
      {
        animal_id: 2, animal_tag: "D-2", programme: "FMD", reason: "QUIET_PERIOD",
        give_from: addDays(TODAY, 20), give_from_estimated: true, stored: true, deferred_on: TODAY,
        detail: { variant: "near_term", ekd: addDays(TODAY, 6) },
      },
      {
        animal_id: 3, animal_tag: "D-3", programme: "FMD", reason: "FITNESS",
        give_from: addDays(TODAY, 14), give_from_estimated: false, stored: false, deferred_on: null,
        detail: { marked_on: TODAY, signs: ["FEVER"], mark_id: 9 },
      },
    ];
    const user = userEvent.setup();
    const dialog = await openRound(user, "Vaccination", /Herd FMD round/, "FMD");
    await review(user, dialog);
    const confirm = await within(dialog).findByRole("button", { name: /^Confirm for 1 animal$/ });
    expect(dialog).toHaveTextContent("D-2");
    expect(dialog).toHaveTextContent("D-3");
    const tick = within(dialog).getAllByRole("checkbox", { name: /Vaccinated anyway/ })[0];
    await user.click(tick);
    await user.click(await within(dialog).findByRole("button", { name: /^Confirm for \d+ animals?$/ }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ expected_animal_ids: [1, 2], vaccine_deferral_given_ids: [2] });
    expect(confirm).toBeTruthy();
  });
});

describe("the tablet's Record link (F8)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F8
  it("shows a vet the guide, the round's Not-fit panel and its open marks", async () => {
    server.use(
      permissionsHandler(["health.view", "health.manage", "tasks.view"]),
      http.get("/api/health/rounds/12", () => HttpResponse.json({
        ...progress(fmdRound, ["FMD"]),
        targets: [{
          animal_id: 1, animal_tag: "D-1", animal_status: "ACTIVE", current_bucket: "BREEDING",
          covered_components: [], exclusion_reason: null, deferrals: [],
        }],
      })),
      http.get("/api/health/fitness-marks", () => HttpResponse.json({ marks: [{
        id: 77, animal_id: 1, animal_tag: "D-1", task_id: 12, marked_on: TODAY, signs: ["ILL"],
        temperature_c: null, recorded_by_id: 4, recorded_at: `${TODAY}T05:00:00Z`, can_void: false,
      }] })),
    );
    window.history.replaceState({}, "", "/health?task_id=12&returnTo=%2Fworker");
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    expect(await within(dialog).findByTestId("vaccination-guide")).toBeInTheDocument();
    expect(await within(dialog).findByTestId("round-fitness")).toBeInTheDocument();
    const marks = await within(dialog).findByTestId("round-fitness-open-marks");
    expect(marks).toHaveTextContent("D-1");
    expect(within(marks).queryByRole("button", { name: "Void" })).not.toBeInTheDocument();
  });
});
