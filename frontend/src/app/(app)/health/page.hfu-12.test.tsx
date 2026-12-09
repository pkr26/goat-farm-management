/**
 * hfu-12: the herd-round dialog's rough edges, page level.
 *
 * - Start on a stale panel could resolve while a record was in flight: the
 *   panel's report bumped the dialog's submission epoch, and the record's
 *   continuation then skipped closing the dialog.
 * - A tick another device made moot (its target excluded) left the record
 *   button blocked.
 * - The record button's pending hint is announced (role status).
 * - The set notes named the vaccine in English on the Telugu screen.
 * - The "more to review" note could outlive the round: a set recorded, then
 *   the round finished (elsewhere, or its last animals left), kept the dialog
 *   open asking for a next set; and a next review the server refused left
 *   the note up beside a raw refusal.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { TE_PEN } from "@/lib/i18n/te-glossary";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

const { pushMock, replaceMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  replaceMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type User = ReturnType<typeof userEvent.setup>;
type Body = Record<string, unknown>;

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

const HINT = "Finish or clear the change to the round list before recording.";

const herdTask: TaskOut = {
  id: 12, title: "Herd PPR round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-12-01T00:00:00Z", created_by_id: null, action_url: null,
};

function roundTarget(id: number, tag: string, excluded: string | null = null) {
  return {
    animal_id: id, animal_tag: tag, animal_status: "ACTIVE", current_bucket: "BREEDING",
    covered_components: [], earlier_dose_components: [], exclusion_reason: excluded,
    excluded_by_id: excluded ? 2 : null, excluded_at: excluded ? "2026-12-08T05:00:00Z" : null,
    inclusion_reason: null, added_at: "2026-12-01T05:00:00Z",
  };
}

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((finish) => { resolve = finish; });
  return { promise, resolve };
}

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function openDialog(user: User) {
  const view = renderWithProviders(<HealthPage />);
  await screen.findByText("Event log");
  await user.click(await screen.findByRole("button", { name: "Add event" }));
  const dialog = await screen.findByRole("dialog", { name: "Add health event" });
  await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
  await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
  await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Herd PPR round/);
  return { dialog, ...view };
}

const recordButton = (dialog: HTMLElement) =>
  within(dialog).getByRole("button", { name: /Review target animals|Confirm for/ });

describe("the round panel on the record dialog (hfu-12)", () => {
  let recordBodies: Body[];
  let previewBodies: Body[];
  let initialized: boolean;
  let excluded: Set<number>;
  let startGate: Promise<void> | null;
  let recordGate: Promise<void> | null;

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    initialized = true;
    excluded = new Set();
    startGate = null;
    recordGate = null;
    const round = () => ({
      task_id: 12, task_status: "PENDING", initialized,
      snapshot_at: initialized ? "2026-12-01T05:00:00Z" : null,
      required_components: ["PPR"], total_targets: initialized ? 2 : 0,
      excluded_targets: excluded.size, covered_targets: 0,
      remaining_units: initialized ? 2 - excluded.size : 0,
      available_additions: initialized ? 0 : 2, limit: 50, offset: 0,
      targets: initialized
        ? [3, 4].map((id) => roundTarget(id, `G-00${id}`, excluded.has(id) ? "Vet said wait" : null))
        : [],
    });
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        if (recordGate) await recordGate;
        const ids = body.expected_animal_ids as number[];
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        const ids = [3, 4].filter((id) => !excluded.has(id));
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "BREEDING", purchase_batch_id: null, task_id: 12,
          round_component: (target.round_component ?? null) as string | null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `G-00${id}`, name: null })),
          target_count: ids.length, max_targets: 250,
        };
        return HttpResponse.json(preview);
      }),
      http.get("/api/health/rounds/12", () => HttpResponse.json(round())),
      http.post("/api/health/rounds/12/start", async () => {
        if (startGate) await startGate;
        initialized = true;
        return HttpResponse.json(round());
      }),
      http.get("/api/health/animals", () => HttpResponse.json({
        animals: [], total: 0, limit: 50, offset: 0,
      })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [herdTask], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(herdTask)),
    );
  });

  it("closes the dialog after a record even when Start resolves while the record is on the wire", async () => {
    // The panel's copy of the round is stale: another device started it, so
    // the review is valid, but this panel still offers Start.
    initialized = false;
    const user = userEvent.setup();
    const { dialog } = await openDialog(user);
    const start = await within(dialog).findByRole("button", { name: "Start herd round" });
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });

    const started = deferred();
    startGate = started.promise;
    const written = deferred();
    recordGate = written.promise;
    await user.click(start);
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));

    // Start lands first, while the dose is still being written.
    started.resolve();
    await within(dialog).findByRole("combobox", { name: "Component being recorded" });
    written.resolve();

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    expect(toast.success).toHaveBeenCalledWith("Health event recorded for 2 animals.");
  });

  it("releases the record when a ticked target is excluded by another device", async () => {
    const user = userEvent.setup();
    const { dialog, queryClient } = await openDialog(user);
    fireEvent.change(await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } });
    await user.click(await within(dialog).findByRole("checkbox", { name: "Select G-004 for exclusion" }));
    expect(recordButton(dialog)).toBeDisabled();

    excluded.add(4);
    await queryClient.invalidateQueries({ queryKey: ["/api/health/rounds/12"] });

    await waitFor(() => expect(recordButton(dialog)).toBeEnabled());
    expect(within(dialog).queryByTestId("round-pending-hint")).not.toBeInTheDocument();
    expect(within(dialog).queryByText(HINT)).not.toBeInTheDocument();
    await user.click(recordButton(dialog));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 1 animal" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ expected_animal_ids: [3] });
  });

  it("announces the pending hint and repeats it inside the panel", async () => {
    const user = userEvent.setup();
    const { dialog } = await openDialog(user);
    await user.click(await within(dialog).findByRole("checkbox", { name: "Select G-004 for exclusion" }));

    const hint = within(dialog).getByTestId("round-pending-hint");
    expect(hint).toHaveAttribute("role", "status");
    expect(hint).toHaveTextContent(HINT);
    expect(recordButton(dialog)).toHaveAccessibleDescription(HINT);
    const panel = within(dialog).getByRole("region", { name: "Herd round progress" });
    expect(within(panel).getByTestId("round-pending-note")).toHaveTextContent(HINT);
    // The live one is the footer's: the panel's line is not a second
    // announcement of the same sentence.
    expect(within(panel).getByTestId("round-pending-note")).not.toHaveAttribute("role");

    await user.click(within(dialog).getByRole("checkbox", { name: "Select G-004 for exclusion" }));
    expect(within(dialog).queryByTestId("round-pending-hint")).not.toBeInTheDocument();
    expect(within(panel).queryByTestId("round-pending-note")).not.toBeInTheDocument();
  });
});

/** A herd round's pen recorded in sets (health-05), and what follows a set. */
describe("the set note follows the round (hfu-12)", () => {
  /** 260 Breeding does still needing the round's vaccine: ids 1..260. */
  const PEN = Array.from({ length: 260 }, (_, index) => index + 1);
  let recordBodies: Body[];
  let previewBodies: Body[];
  let recorded: Set<number>;
  let component: string;
  /** The round's status the next GET reports. */
  let roundStatus: string;
  /** Set: the round's remaining doses the next GET reports. */
  let remainingOverride: number | null;
  /** Set: the next review is refused with this status and detail. */
  let refuseReview: { status: number; detail: string; code?: string } | null;
  let roundReads: URL[];

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    recorded = new Set();
    component = "PPR";
    roundStatus = "PENDING";
    remainingOverride = null;
    refuseReview = null;
    roundReads = [];
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const ids = body.expected_animal_ids as number[];
        ids.forEach((id) => recorded.add(id));
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        if (refuseReview) {
          return HttpResponse.json(
            { detail: refuseReview.detail, ...(refuseReview.code ? { code: refuseReview.code } : {}) },
            { status: refuseReview.status },
          );
        }
        const remaining = PEN.filter((id) => !recorded.has(id));
        const ids = remaining.slice(0, 250);
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "BREEDING", purchase_batch_id: null, task_id: 12,
          round_component: (target.round_component ?? null) as string | null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `D-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 24),
          target_count: ids.length, max_targets: 250,
          has_more: remaining.length > ids.length,
          matching_count: remaining.length,
        };
        return HttpResponse.json(preview);
      }),
      http.get("/api/health/rounds/12", ({ request }) => {
        roundReads.push(new URL(request.url));
        return HttpResponse.json({
          task_id: 12, task_status: roundStatus, initialized: true,
          snapshot_at: "2026-12-01T05:00:00Z", required_components: [component],
          total_targets: 260, excluded_targets: 0, covered_targets: recorded.size,
          remaining_units: remainingOverride ?? 260 - recorded.size,
          available_additions: 0, limit: 50, offset: 0, targets: [],
        });
      }),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [herdTask], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(herdTask)),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
    window.history.replaceState({}, "", "/health");
  });

  async function linkRound(user: User) {
    const view = await openDialog(user);
    fireEvent.change(
      await within(view.dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: component } },
    );
    return view;
  }

  async function recordFirstSet(user: User, dialog: HTMLElement) {
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 250 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
  }

  it("closes the dialog as after the last set when the round is finished once the set is saved", async () => {
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    // Someone else records the pen's last 10 does while this set is saved:
    // the round closes with it.
    server.use(http.post("/api/health/events", async ({ request }) => {
      const body = (await request.json()) as Body;
      recordBodies.push(body);
      PEN.forEach((id) => recorded.add(id));
      roundStatus = "DONE";
      const ids = body.expected_animal_ids as number[];
      return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
    }));
    await recordFirstSet(user, dialog);

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    // The round was read after the set, not just the panel's page.
    expect(roundReads.some((url) => url.searchParams.get("limit") === "1")).toBe(true);
    expect(previewBodies).toHaveLength(1);
  });

  it("closes the dialog when the round has no dose left even though its duty is still open", async () => {
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    server.use(http.post("/api/health/events", async ({ request }) => {
      const body = (await request.json()) as Body;
      recordBodies.push(body);
      remainingOverride = 0;
      const ids = body.expected_animal_ids as number[];
      return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
    }));
    await recordFirstSet(user, dialog);
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
  });

  it("returns a deep-linked dialog to the duty board when the round finished with the set", async () => {
    window.history.replaceState({}, "", "/health?task_id=12&returnTo=%2Ftasks%3Ftab%3Dtoday");
    server.use(http.post("/api/health/events", async ({ request }) => {
      const body = (await request.json()) as Body;
      recordBodies.push(body);
      roundStatus = "DONE";
      const ids = body.expected_animal_ids as number[];
      return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
    }));
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    fireEvent.change(
      await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } },
    );
    await recordFirstSet(user, dialog);
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/tasks?tab=today"));
  });

  it("keeps the dialog and its note while the round still has the pen's next set", async () => {
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await recordFirstSet(user, dialog);
    await waitFor(() => expect(roundReads.some((url) => url.searchParams.get("limit") === "1")).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
    expect(within(dialog).getByTestId("health-chunk-next")).toBeInTheDocument();
  });

  it("clears the note and says the pen is finished for the vaccine when the next review finds nobody", async () => {
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await recordFirstSet(user, dialog);
    await within(dialog).findByTestId("health-chunk-next");

    refuseReview = { status: 400, detail: "No active animals match the given scope" };
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));

    const finished = await within(dialog).findByTestId("health-round-finished");
    expect(finished).toHaveTextContent(
      "No animal on this round's list in Breeding still needs PPR: this pen is done for it.");
    expect(finished).toHaveAttribute("role", "status");
    expect(within(dialog).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
    // No raw refusal beside it.
    expect(within(dialog).queryByText(/No active animals match/)).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("clears the note and says the round is finished when the next review is refused as closed", async () => {
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await recordFirstSet(user, dialog);
    await within(dialog).findByTestId("health-chunk-next");

    refuseReview = {
      status: 409, detail: "Linked health task is not pending or compatible", code: "LIFECYCLE_CONFLICT",
    };
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));

    expect(await within(dialog).findByTestId("health-round-finished")).toHaveTextContent(
      "This pen's round is already finished.");
    expect(within(dialog).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps the server's refusal for a first review that finds nobody (no set saved yet)", async () => {
    refuseReview = { status: 400, detail: "No active animals match the given scope" };
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("alert");
    expect(within(dialog).queryByTestId("health-round-finished")).not.toBeInTheDocument();
  });

  it("names the round's vaccine in Telugu in the set notes", async () => {
    component = "Enterotoxaemia (ET)";
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", "/health?task_id=12");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: "ఆరోగ్య నమోదు చేర్చు" });
    await pickOption(
      user, within(dialog).getByRole("combobox", { name: `${TE_PEN.one} *` }), "సంతానోత్పత్తి",
    );
    fireEvent.change(
      await within(dialog).findByRole("combobox", { name: "నమోదు చేస్తున్న భాగం" }),
      { target: { value: "Enterotoxaemia (ET)" } },
    );
    const et = "చిటుకు రోగం (ET)";
    expect(te["taskGen.programme.et"]).toBe(et);

    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const progress = await within(dialog).findByTestId("health-chunk-progress");
    expect(progress).toHaveTextContent(et);
    expect(progress.textContent ?? "").not.toContain("Enterotoxaemia");

    await user.click(within(dialog).getByRole("button", { name: "250 మేకల కోసం నిర్ధారించండి" }));
    const note = await within(dialog).findByTestId("health-chunk-next");
    expect(note).toHaveTextContent(et);
    expect(note.textContent ?? "").not.toContain("Enterotoxaemia");

    // The pen finished for ET: said with the Telugu name too.
    refuseReview = { status: 400, detail: "No active animals match the given scope" };
    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const finished = await within(dialog).findByTestId("health-round-finished");
    expect(finished).toHaveTextContent(et);
    expect(finished.textContent ?? "").not.toMatch(/[A-Za-z]{4,}/);
  });
});
