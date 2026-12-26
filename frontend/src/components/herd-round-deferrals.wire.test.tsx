/**
 * herd-round-deferrals-and-spacing, verification round 5 (convergence): each
 * route this cluster added or changed, called from the surface that calls it
 * in the app, through the real client wrapper (generated client ->
 * customInstance -> apiFetch -> the idempotency transport -> fetch), and
 * checked against what the server publishes for it (src/test/openapi-wire.ts):
 * the Idempotency-Key a route requires and none it does not take, its farm
 * header, its query and its JSON body. Round 5 found the Not-fit panel's
 * Void sending no key to a route that refuses a keyless request; this file
 * audits the panel's three calls, the round panel's read, exclusion and
 * addition, and the web board's skip of a vaccine list.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  FitnessMarkSummaryOut, HealthRoundOut, HealthRoundTargetOut, TaskOut, TaskTabsOut,
} from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { useAuth } from "@/lib/auth-context";
import { farmToday } from "@/lib/format";
import { LanguageProvider } from "@/lib/i18n";
import { refuseKeyless, server } from "@/test/msw-server";
import { watchWire, type WireWatch } from "@/test/openapi-wire";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { FitnessMarkPanel } from "./fitness-mark-panel";
import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = farmToday();
const TASK = 91;
/** An Idempotency-Key as the transport mints it (a v4 UUID). */
const MINTED_KEY = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

let wire: WireWatch;

beforeEach(() => {
  wire = watchWire();
});

afterEach(() => {
  wire.stop();
  window.localStorage.clear();
});

/** The app shell's gate (src/app/(app)/app-layout-client.tsx): a page
 *  renders only once a user is signed in with a farm selected, so every
 *  request it sends carries X-Farm-Id. */
function SignedInWithAFarm({ children }: { children: ReactNode }) {
  const { loading, user, farmId } = useAuth();
  return loading || !user || !farmId ? null : <>{children}</>;
}

/** The one request to ``route``, which the server would take as sent. */
async function sentOnce(route: string) {
  await waitFor(async () => expect(await wire.to(route)).toHaveLength(1));
  const [record] = await wire.to(route);
  expect(record!.problems, `${route} as the app sent it`).toEqual([]);
  return record!;
}

function mark(id: number, overrides: Partial<FitnessMarkSummaryOut> = {}): FitnessMarkSummaryOut {
  return {
    id, animal_id: 6, animal_tag: "BUCK-6", task_id: TASK, marked_on: TODAY, signs: ["FEVER"],
    temperature_c: 40.6, note: null, recorded_by_id: 1, recorded_at: `${TODAY}T05:00:00Z`,
    voided_at: null, voided_by_id: null, void_reason: null, can_void: true, ...overrides,
  };
}

describe("the Not-fit panel's calls (R8, R29)", () => {
  function renderPanel() {
    return renderWithProviders(
      <LanguageProvider>
        <SignedInWithAFarm>
          <FitnessMarkPanel taskId={TASK} taskDueDate={TODAY}
            goats={[{ id: 5, tag: "DOE-5" }, { id: 6, tag: "BUCK-6" }]} />
        </SignedInWithAFarm>
      </LanguageProvider>,
    );
  }

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-MARKS-LIST
  it("reads its goats' open marks with one animal_id per goat", async () => {
    renderPanel();
    const read = await sentOnce("GET /api/health/fitness-marks");
    expect(new URL(read.url).searchParams.getAll("animal_id")).toEqual(["5", "6"]);
    expect(read.idempotencyKey).toBeNull();
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-MARK
  it("records a mark with the body the route takes and the transport's key", async () => {
    server.use(http.post("/api/health/fitness-marks", () => HttpResponse.json({
      marks: [mark(71)], deferred: [], round: null, vet_review_task_ids: [], killed_vaccines_wait: true,
    })));
    const user = userEvent.setup();
    renderPanel();
    await user.click(await screen.findByTestId("fitness-mark-panel-open"));
    await user.click(screen.getByTestId("fitness-mark-panel-goat-6"));
    await user.click(screen.getByTestId("fitness-mark-panel-sign-FEVER"));
    await user.type(screen.getByTestId("fitness-mark-panel-temperature"), "40.6");
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    const sent = await sentOnce("POST /api/health/fitness-marks");
    expect(sent.body).toEqual({ task_id: TASK, animal_ids: [6], signs: ["FEVER"], temperature_c: 40.6 });
    // The route accepts the key (an identical mark the same day is also a
    // replay server-side); the transport sends it, so a lost answer is
    // replayed with its vet-review ids instead of judged again.
    expect(sent.idempotencyKey).toMatch(MINTED_KEY);
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-MARK-VOID
  it("voids a mark with the Idempotency-Key the route requires", async () => {
    let listed = [mark(71)];
    server.use(
      http.get("/api/health/fitness-marks", () => HttpResponse.json({ marks: listed })),
      http.post("/api/health/fitness-marks/:markId/void", async ({ request, params }) => {
        const keyless = refuseKeyless(request);
        if (keyless) return keyless;
        const { reason } = (await request.json()) as { reason: string };
        listed = listed.filter((item) => item.id !== Number(params.markId));
        return HttpResponse.json(mark(71, { voided_at: `${TODAY}T06:00:00Z`, void_reason: reason, can_void: false }));
      }),
    );
    const user = userEvent.setup();
    renderPanel();
    await user.click(await screen.findByTestId("fitness-mark-panel-void-71"));
    await user.type(screen.getByTestId("fitness-mark-panel-void-reason-71"), "Marked the wrong goat");
    await user.click(screen.getByTestId("fitness-mark-panel-void-confirm-71"));
    const sent = await sentOnce("POST /api/health/fitness-marks/{mark_id}/void");
    expect(new URL(sent.url).pathname).toBe("/api/health/fitness-marks/71/void");
    expect(sent.body).toEqual({ reason: "Marked the wrong goat" });
    expect(sent.idempotencyKey).toMatch(MINTED_KEY);
    await waitFor(() => expect(screen.queryByTestId("fitness-mark-panel-open-mark-71")).not.toBeInTheDocument());
  });
});

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 5, animal_tag: "DOE-5", animal_status: "ACTIVE", current_bucket: "FOUNDATION",
    covered_components: [], earlier_dose_components: [], exclusion_reason: null, excluded_by_id: null,
    excluded_at: null, inclusion_reason: null, added_at: `${TODAY}T00:30:00Z`, also_asked_by: [],
    deferrals: [], ...overrides,
  };
}

function round(overrides: Partial<HealthRoundOut> = {}): HealthRoundOut {
  return {
    task_id: TASK, task_status: "PENDING", initialized: true, snapshot_at: `${TODAY}T00:30:00Z`,
    required_components: ["FMD"], total_targets: 2, excluded_targets: 0, covered_targets: 0,
    remaining_units: 2, available_additions: 1, quarantine_animals: 0, young_stock_animals: 0,
    young_stock_gap_components: [], young_stock_min_age_months: 4, limit: 50, offset: 0,
    deferred_targets: 0, deferred_units: 0, open_disease_holds: [], open_disease_hold_count: 0,
    targets: [target({}), target({ animal_id: 6, animal_tag: "BUCK-6" })],
    ...overrides,
  };
}

describe("the round panel's calls", () => {
  function renderRound(body: HealthRoundOut, isOwner = false) {
    server.use(
      http.get(`/api/health/rounds/${TASK}`, () => HttpResponse.json(body)),
      http.post(`/api/health/rounds/${TASK}/exclusions`, () => HttpResponse.json(body)),
      http.post(`/api/health/rounds/${TASK}/targets`, () => HttpResponse.json(body)),
      http.get("/api/health/animals", () => HttpResponse.json({
        animals: [{ id: 31, tag_number: "NEW-31", name: null, current_bucket: "FOUNDATION" }],
        total: 1, limit: 50, offset: 0,
      })),
    );
    return renderWithProviders(
      <LanguageProvider>
        <SignedInWithAFarm>
          <HealthRoundProgress taskId={TASK} component="" onComponentChange={vi.fn()}
            onCohortChange={vi.fn()} isOwner={isOwner} taskDueDate={TODAY} />
        </SignedInWithAFarm>
      </LanguageProvider>,
    );
  }

  async function roundTick(tag: string): Promise<HTMLElement> {
    const ticks = await screen.findAllByRole("checkbox", { name: new RegExp(tag) });
    const panel = screen.queryByTestId("round-fitness");
    const own = ticks.find((tick) => !panel?.contains(tick));
    if (!own) throw new Error(`no round tick for ${tag}`);
    return own;
  }

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-ROUND
  it("reads the round with the paging the route takes", async () => {
    renderRound(round());
    const read = await sentOnce("GET /api/health/rounds/{task_id}");
    expect(new URL(read.url).searchParams.get("limit")).toBe("50");
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-ROUND
  it("starts a round (its snapshot writes the deferral rows) with no body and no key", async () => {
    server.use(http.post(`/api/health/rounds/${TASK}/start`, () => HttpResponse.json(round())));
    const user = userEvent.setup();
    renderRound(round({ initialized: false, snapshot_at: null, targets: [] }));
    await user.click(await screen.findByRole("button", { name: "Start herd round" }));
    const sent = await sentOnce("POST /api/health/rounds/{task_id}/start");
    expect(sent.body).toBeUndefined();
    expect(sent.idempotencyKey).toBeNull();
  });

  /** The ending kinds, each by a user the round offers it to ('No dose
   *  owed' is the farm owner's alone). */
  const ENDING_KINDS = [["NOT_ELIGIBLE", false], ["NO_DOSE_OWED", true]] as const;

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-EXCLUSIONS
  it.each(ENDING_KINDS)("leaves a goat out as %s with the body the route takes and no key", async (kind, isOwner) => {
    const user = userEvent.setup();
    renderRound(round(), isOwner);
    await user.click(await roundTick("BUCK-6"));
    await user.selectOptions(screen.getByTestId("round-exclusion-kind-select"), kind);
    await user.type(screen.getByTestId("round-reason"), "Vet: not this round");
    await user.click(screen.getByTestId("round-exclude"));
    const sent = await sentOnce("POST /api/health/rounds/{task_id}/exclusions");
    expect(sent.body).toEqual({ animal_ids: [6], reason: "Vet: not this round", exclusion_kind: kind });
    // The route takes no key: an exclusion is judged again on a retry (an
    // identical one by the same person is a replay server-side).
    expect(sent.idempotencyKey).toBeNull();
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-TARGETS
  it("adds a goat with no exclusion kind (an addition takes the default)", async () => {
    const user = userEvent.setup();
    renderRound(round());
    await roundTick("BUCK-6");
    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: /NEW-31/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await user.type(screen.getByTestId("round-reason"), "Bought from Bodhan market");
    await user.click(screen.getByTestId("round-add"));
    const sent = await sentOnce("POST /api/health/rounds/{task_id}/targets");
    expect(sent.body).toEqual({ animal_ids: [31], reason: "Bought from Bodhan market" });
    expect(sent.idempotencyKey).toBeNull();
  });
});

function boardDuty(id: number, title: string, overrides: Partial<TaskOut>): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: TODAY, status: "PENDING", category: "OTHER",
    auto_generated: true, animal_id: null, purchase_batch_id: null, breeding_record_id: null,
    assigned_role_id: null, assigned_user_id: null, recur_days: null, recurring_series_id: null,
    completed_by_id: null, completed_at: null, verified_by_id: null, verified_at: null,
    verification_note: null, skipped_by_id: null, skipped_at: null, skip_reason: null,
    rejected_by_id: null, rejected_at: null, created_at: `${TODAY}T00:30:00Z`, created_by_id: null,
    action_url: null, requires_form: false, ...overrides,
  };
}

describe("the web board's skip of a vaccine list", () => {
  const OWED = boardDuty(71, "Owed PPR doses — listed animals only", {
    category: "VACCINE",
    title_key: "owed_vaccine_dose_session",
    title_args: { session: TODAY, components: ["PPR"], animal_ids: [4], part: 1, due_date: TODAY },
    action_url: "/health/new?task_id=71",
    requires_form: true,
  });

  function board(today: TaskOut[]): TaskTabsOut {
    return {
      today, overdue: [], upcoming: [], awaiting: [], completed: [], today_total: today.length,
      today_offset: 0, overdue_total: 0, overdue_offset: 0, upcoming_total: 0, upcoming_offset: 0,
      awaiting_total: 0, awaiting_offset: 0, active_limit: 50, completed_total: 0, completed_limit: 50,
      completed_offset: 0,
    };
  }

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-SKIP
  it("skips an owed-doses list with its reason and the transport's key", async () => {
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([OWED]))),
      http.post("/api/tasks/71/skip", () => HttpResponse.json({ ...OWED, status: "SKIPPED" })),
    );
    const user = userEvent.setup();
    const view = renderWithProviders(
      <LanguageProvider><SignedInWithAFarm><TasksPage /></SignedInWithAFarm></LanguageProvider>,
      createTestQueryClient(),
    );
    await view.waitForAuthIdle();
    const cell = await within(await screen.findByRole("table")).findByText(/^Owed PPR doses/);
    const row = cell.closest("tr")!;
    await user.click(within(row).getByRole("button", { name: "Skip" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("skip-vaccine-hint-71")).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText(/Reason/), "No PPR vaccine in stock");
    await user.click(within(dialog).getByRole("button", { name: "Skip task" }));
    const sent = await sentOnce("POST /api/tasks/{task_id}/skip");
    expect(sent.body).toMatchObject({ reason: "No PPR vaccine in stock" });
    expect(sent.idempotencyKey).toMatch(MINTED_KEY);
  });
});
