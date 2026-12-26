/**
 * herd-round-deferrals-and-spacing, verification round 5 (convergence): the
 * health page's calls to the routes this cluster changed, as the real client
 * wrapper sends them (generated client -> customInstance -> apiFetch -> the
 * idempotency transport -> fetch), checked against what the server publishes
 * (src/test/openapi-wire.ts): a one-goat record's deferral check, a
 * VACCINE herd round's backdated pen review (event_date, dosed_on) and its
 * record, an unlinked pen review that says what the record gives
 * (vaccine), and a record that names a goat 'Vaccinated anyway'
 * (vaccine_deferral_given_ids, with the record's Idempotency-Key).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import type { ReactNode } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, HealthRoundOut, TaskOut } from "@/api/generated/models";
import { useAuth } from "@/lib/auth-context";
import { addDays, farmToday } from "@/lib/format";
import { server } from "@/test/msw-server";
import { watchWire, type WireWatch } from "@/test/openapi-wire";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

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
type User = ReturnType<typeof userEvent.setup>;
const TODAY = farmToday();
const MINTED_KEY = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function roundTask(id: number, title: string): TaskOut {
  return {
    id, title, title_key: null, title_args: { due_date: TODAY }, due_date: TODAY,
    status: "PENDING", category: "VACCINE", auto_generated: true, animal_id: null,
    purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
    assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
    completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
    skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
    rejected_at: null, created_at: "2026-11-01T00:00:00Z", created_by_id: null, action_url: null,
  };
}

const fmdRound = roundTask(12, "Herd FMD round");

function progress(): HealthRoundOut {
  return {
    task_id: 12, task_status: "PENDING", initialized: true, snapshot_at: `${TODAY}T00:30:00Z`,
    required_components: ["FMD"], total_targets: 3, excluded_targets: 0, covered_targets: 0,
    remaining_units: 3, available_additions: 0, quarantine_animals: 0, quarantine_joins_on_release: true,
    young_stock_animals: 0, young_stock_gap_components: [], young_stock_min_age_months: null,
    combined_targets: [], targets: [], limit: 50, offset: 0,
  };
}

const quiet = {
  animal_id: 3, animal_tag: "G-003", programme: null, reason: "QUIET_PERIOD",
  give_from: addDays(TODAY, 20), give_from_estimated: true, stored: false, deferred_on: null,
  detail: { variant: "near_term", ekd: addDays(TODAY, 6) },
};

let wire: WireWatch;
let deferred: HealthBulkTargetPreviewOut["deferred"];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  deferred = [];
  wire = watchWire();
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION" }],
      total: 1, limit: 50, offset: 0,
    })),
    http.post("/api/health/events", () => HttpResponse.json([], { status: 201 })),
    http.post("/api/health/events/preview", async ({ request }) => {
      const target = (await request.json()) as Body;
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
    http.get("/api/health/rounds/12", () => HttpResponse.json(progress())),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [fmdRound], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", () => HttpResponse.json(fmdRound)),
    // A backdated vaccination asks its dose day (medicine-register I24).
    http.post("/api/health/events/medicine-check", () => HttpResponse.json({
      applies: true, dose_day_matters: true, alternatives: [], cautions: [], doses: [], notes: [],
      pairs: [], rows: [], prescription: null, tick_check: null, tick_drug: null,
    })),
  );
});

afterEach(() => {
  wire.stop();
  window.localStorage.clear();
  document.documentElement.lang = "en";
  window.history.replaceState({}, "", "/health");
});

/** The app shell's gate (src/app/(app)/app-layout-client.tsx): the page
 *  renders once a user is signed in with a farm selected. */
function SignedInWithAFarm({ children }: { children: ReactNode }) {
  const { loading, user, farmId } = useAuth();
  return loading || !user || !farmId ? null : <>{children}</>;
}

/** Every request to ``route``, each of which the server takes as sent. */
async function sentTo(route: string, count = 1) {
  await waitFor(async () => expect((await wire.to(route)).length).toBeGreaterThanOrEqual(count));
  const records = await wire.to(route);
  for (const record of records) expect(record.problems, `${route} as the app sent it`).toEqual([]);
  return records;
}

async function openDialog(user: User) {
  renderWithProviders(<SignedInWithAFarm><HealthPage /></SignedInWithAFarm>);
  await screen.findByText("Event log");
  await user.click(await screen.findByRole("button", { name: "Add event" }));
  return screen.findByRole("dialog", { name: "Add health event" });
}

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

function setDate(dialog: HTMLElement, iso: string) {
  fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: iso } });
}

async function review(user: User, dialog: HTMLElement) {
  const before = (await wire.to("POST /api/health/events/preview")).length;
  const button = within(dialog).getByRole("button", { name: /^(Review target animals|Confirm for \d+ animals?)$/ });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  await waitFor(async () =>
    expect((await wire.to("POST /api/health/events/preview")).length).toBeGreaterThan(before));
}

describe("the health page's calls to the cluster's routes (verification round 5)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-DEFERRAL-CHECK, HRDS-F11-WIRE-RECORD
  it("checks a one-goat vaccination, then records her 'Vaccinated anyway' with the record's key", async () => {
    server.use(http.post("/api/health/events/vaccine-deferral-check", () =>
      HttpResponse.json({ applies: true, deferrals: [quiet] })));
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Animal *" }));
    await user.click(await screen.findByRole("option", { name: /G-003/ }));
    // A backdated dose given today: the check judges her dose day.
    setDate(dialog, addDays(TODAY, -3));
    await user.click(await within(dialog).findByTestId("medicine-dose-day-today"));
    await waitFor(async () => expect(
      (await wire.to("POST /api/health/events/vaccine-deferral-check")).some(
        (record) => (record.body as Body).dosed_on === TODAY),
    ).toBe(true));
    const checks = await sentTo("POST /api/health/events/vaccine-deferral-check");
    for (const check of checks) expect(check.idempotencyKey).toBeNull();
    expect(checks.at(-1)!.body).toMatchObject({ animal_id: 3, type: "VACCINE", date: addDays(TODAY, -3), dosed_on: TODAY });
    await user.click(await within(dialog).findByTestId("health-animal-given-anyway"));
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    const [record] = await sentTo("POST /api/health/events");
    expect(record!.body).toMatchObject({ scope: "animal", animal_id: 3, dosed_on: TODAY, vaccine_deferral_given_ids: [3] });
    expect(record!.idempotencyKey).toMatch(MINTED_KEY);
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-PREVIEW, HRDS-F11-WIRE-RECORD
  it("reviews a backdated herd-round pen on its dose day and records the set with a goat given anyway", async () => {
    deferred = [{
      animal_id: 2, animal_tag: "D-2", programme: "FMD", reason: "QUIET_PERIOD",
      give_from: addDays(TODAY, 20), give_from_estimated: true, stored: true, deferred_on: TODAY,
      detail: { variant: "near_term", ekd: addDays(TODAY, 6) },
    }];
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await chooseEventType(user, dialog, "Vaccination");
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Herd FMD round/);
    fireEvent.change(
      await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "FMD" } },
    );
    // As the crew does it (HRDS-F3-DOSE-DAY's sequence): a same-day review,
    // then the date moved back and the dose day answered 'given today'.
    await review(user, dialog);
    const earlier = addDays(TODAY, -3);
    setDate(dialog, earlier);
    await user.click(await within(dialog).findByTestId("medicine-dose-day-today"));
    await review(user, dialog);
    const reviews = await sentTo("POST /api/health/events/preview", 2);
    expect(reviews.at(-1)!.body).toMatchObject({
      scope: "bucket", bucket: "BREEDING", task_id: 12, round_component: "FMD", allow_partial: true,
      event_date: earlier, dosed_on: TODAY,
    });
    for (const item of reviews) expect(item.idempotencyKey).toBeNull();
    const tick = within(dialog).getAllByRole("checkbox", { name: /Vaccinated anyway/ })[0]!;
    await user.click(tick);
    await user.click(await within(dialog).findByRole("button", { name: /^Confirm for \d+ animals?$/ }));
    const [record] = await sentTo("POST /api/health/events");
    expect(record!.body).toMatchObject({
      scope: "bucket", bucket: "BREEDING", task_id: 12, date: earlier, dosed_on: TODAY,
      expected_animal_ids: [1, 3, 2], vaccine_deferral_given_ids: [2],
    });
    expect(record!.idempotencyKey).toMatch(MINTED_KEY);
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-PREVIEW
  it("reviews an unlinked pen vaccination with the record's facts (vaccine)", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await chooseEventType(user, dialog, "Vaccination");
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    fireEvent.change(within(dialog).getByLabelText(/Product name/), { target: { value: "Raksha Ovac" } });
    await review(user, dialog);
    const reviews = await sentTo("POST /api/health/events/preview");
    const body = reviews.at(-1)!.body as Body;
    expect(body).not.toHaveProperty("task_id");
    expect(body.vaccine).toMatchObject({ date: TODAY, product_name: "Raksha Ovac" });
  });
});
