/**
 * hfu-12 independent verification, page level (the herd-round record dialog).
 *
 * What the implementer's own tests leave open:
 * - a round closed elsewhere (not just one target excluded) releases a record
 *   held by a tick and a reason;
 * - a round refetch that makes no tick moot keeps the reviewed set (the new
 *   prune must not drop it with a spurious report);
 * - Start landing while a REVIEW is on the wire still drops that review (the
 *   cohort's own epoch kept the pre-fix guard), and a fresh review works;
 * - the round read after a set: a late answer never closes a NEW dialog
 *   session; a failed read keeps the note quietly; a next review started
 *   first owns the dialog;
 * - the "pen finished" note follows the pen: it goes when another pen is
 *   picked, and a review there is not marked finished;
 * - the Telugu screen: the open-ended set note and the round-finished note,
 *   and the announced pending hint.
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

function roundTarget(id: number, tag: string, covered: string[] = []) {
  return {
    animal_id: id, animal_tag: tag, animal_status: "ACTIVE", current_bucket: "BREEDING",
    covered_components: covered, earlier_dose_components: [], exclusion_reason: null,
    excluded_by_id: null, excluded_at: null, inclusion_reason: null,
    added_at: "2026-12-01T05:00:00Z",
  };
}

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((finish) => { resolve = finish; });
  return { promise, resolve };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 80));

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

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  window.history.replaceState({}, "", "/health");
});

describe("the round panel and the record button, independent (hfu-12)", () => {
  let recordBodies: Body[];
  let previewBodies: Body[];
  let initialized: boolean;
  let status: string;
  let covered: Record<number, string[]>;
  let startGate: Promise<void> | null;
  let previewGate: Promise<void> | null;

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    initialized = true;
    status = "PENDING";
    covered = {};
    startGate = null;
    previewGate = null;
    const round = () => ({
      task_id: 12, task_status: status, initialized,
      snapshot_at: initialized ? "2026-12-01T05:00:00Z" : null,
      required_components: ["PPR"], total_targets: initialized ? 2 : 0,
      excluded_targets: 0, covered_targets: Object.keys(covered).length,
      remaining_units: initialized ? 2 - Object.keys(covered).length : 0,
      available_additions: initialized ? 0 : 2, limit: 50, offset: 0,
      targets: initialized ? [3, 4].map((id) => roundTarget(id, `G-00${id}`, covered[id] ?? [])) : [],
    });
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const ids = body.expected_animal_ids as number[];
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        if (previewGate) await previewGate;
        const ids = [3, 4];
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

  it("releases a record held by a tick and a reason once the round is closed elsewhere", async () => {
    const user = userEvent.setup();
    const { dialog, queryClient } = await openDialog(user);
    fireEvent.change(await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } });
    await user.click(await within(dialog).findByRole("checkbox", { name: "Select G-004 for exclusion" }));
    await user.type(within(dialog).getByRole("textbox", { name: "Reason for cohort change" }), "Lame");
    expect(recordButton(dialog)).toBeDisabled();
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);

    status = "DONE";
    await queryClient.invalidateQueries({ queryKey: ["/api/health/rounds/12"] });

    await waitFor(() => expect(recordButton(dialog)).toBeEnabled());
    expect(within(dialog).queryByTestId("round-pending-hint")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("round-pending-note")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("textbox", { name: "Reason for cohort change" })).not.toBeInTheDocument();
    expect(within(dialog).getByRole("checkbox", { name: "Select G-004 for exclusion" })).not.toBeChecked();
  });

  it("keeps the reviewed set when a round refetch makes no tick moot", async () => {
    const user = userEvent.setup();
    const { dialog, queryClient } = await openDialog(user);
    fireEvent.change(await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } });
    await within(dialog).findByRole("checkbox", { name: "Select G-004 for exclusion" });
    await user.click(recordButton(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });

    // The round changes under the panel (a count moves), but nothing ticked.
    covered = { 9: ["PPR"] };
    await queryClient.invalidateQueries({ queryKey: ["/api/health/rounds/12"] });
    await settle();
    expect(within(dialog).getByRole("button", { name: "Confirm for 2 animals" })).toBeEnabled();
    expect(previewBodies).toHaveLength(1);
  });

  it("still drops a review that was on the wire when Start lands, and a fresh review works", async () => {
    // A stale panel offers Start (another device started the round).
    initialized = false;
    const user = userEvent.setup();
    const { dialog } = await openDialog(user);
    const start = await within(dialog).findByRole("button", { name: "Start herd round" });
    const started = deferred();
    startGate = started.promise;
    const reviewed = deferred();
    previewGate = reviewed.promise;
    await user.click(start);
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await waitFor(() => expect(previewBodies).toHaveLength(1));

    started.resolve();
    await within(dialog).findByRole("combobox", { name: "Component being recorded" });
    previewGate = null;
    reviewed.resolve();
    await settle();
    // The review described the cohort before Start declared it.
    expect(within(dialog).queryByRole("button", { name: /Confirm for/ })).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });
    expect(previewBodies).toHaveLength(2);
  });

  it("announces the pending hint in Telugu and repeats it in the panel", async () => {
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
    const box = await within(dialog).findByRole("checkbox", { name: "మినహాయించడానికి G-004 ఎంచుకోండి" });
    await user.click(box);
    const expected = te["health.round.finishPendingChange"] ?? "missing";
    const hint = within(dialog).getByTestId("round-pending-hint");
    expect(hint).toHaveAttribute("role", "status");
    expect(hint).toHaveTextContent(expected);
    expect(within(dialog).getByTestId("round-pending-note")).toHaveTextContent(expected);
  });
});

/** A herd round's pen recorded in sets (health-05), and what follows a set. */
describe("the set note follows the round, independent (hfu-12)", () => {
  const PEN = Array.from({ length: 260 }, (_, index) => index + 1);
  let recordBodies: Body[];
  let previewBodies: Body[];
  let recorded: Set<number>;
  let component: string;
  let roundStatus: string;
  let refuseReview: { status: number; detail: string; code?: string } | null;
  /** Set: the round read after a set (limit=1) waits for it. */
  let roundReadGate: Promise<void> | null;
  /** Set: the round read after a set fails with this status. */
  let roundReadFails: number | null;
  /** Unset: the preview reports no total (the open-ended set note). */
  let reportTotal: boolean;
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
    refuseReview = null;
    roundReadGate = null;
    roundReadFails = null;
    reportTotal = true;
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
          scope: "bucket", bucket: target.bucket as HealthBulkTargetPreviewOut["bucket"],
          purchase_batch_id: null, task_id: 12,
          round_component: (target.round_component ?? null) as string | null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `D-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 24),
          target_count: ids.length, max_targets: 250,
          has_more: remaining.length > ids.length,
          matching_count: reportTotal ? remaining.length : null,
        };
        return HttpResponse.json(preview);
      }),
      http.get("/api/health/rounds/12", async ({ request }) => {
        const url = new URL(request.url);
        roundReads.push(url);
        if (url.searchParams.get("limit") === "1") {
          if (roundReadGate) await roundReadGate;
          if (roundReadFails !== null) {
            return HttpResponse.json({ detail: "Internal Server Error" }, { status: roundReadFails });
          }
        }
        return HttpResponse.json({
          task_id: 12, task_status: roundStatus, initialized: true,
          snapshot_at: "2026-12-01T05:00:00Z", required_components: [component],
          total_targets: 260, excluded_targets: 0, covered_targets: recorded.size,
          remaining_units: 260 - recorded.size,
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

  const readAfterSet = () => roundReads.some((url) => url.searchParams.get("limit") === "1");

  it("never lets a late round read close a dialog opened since", async () => {
    const gate = deferred();
    roundReadGate = gate.promise;
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await recordFirstSet(user, dialog);
    await within(dialog).findByTestId("health-chunk-next");
    await waitFor(() => expect(readAfterSet()).toBe(true));

    // The operator closes this dialog and starts another record.
    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const second = await screen.findByRole("dialog", { name: "Add health event" });
    await user.type(within(second).getByLabelText(/^Dose/), "2 ml");

    // The old session's read lands: the round is finished.
    roundStatus = "DONE";
    roundReadGate = null;
    gate.resolve();
    await settle();
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
    expect(within(second).getByLabelText(/^Dose/)).toHaveValue("2 ml");
    expect(pushMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();
  });

  it("keeps the note, quietly, when the round read after a set fails", async () => {
    roundReadFails = 500;
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await recordFirstSet(user, dialog);
    await waitFor(() => expect(readAfterSet()).toBe(true));
    await settle();
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
    expect(within(dialog).getByTestId("health-chunk-next")).toBeInTheDocument();
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    // The next set can still be reviewed.
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("button", { name: "Confirm for 10 animals" });
  });

  it("lets a next review started before the round read lands own the dialog", async () => {
    const gate = deferred();
    roundReadGate = gate.promise;
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await recordFirstSet(user, dialog);
    await within(dialog).findByTestId("health-chunk-next");

    // The round closes elsewhere; the operator reviews the next set at once.
    refuseReview = {
      status: 409, detail: "Linked health task is not pending or compatible", code: "LIFECYCLE_CONFLICT",
    };
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const finished = await within(dialog).findByTestId("health-round-finished");
    expect(finished).toHaveAttribute("data-kind", "round");
    expect(finished).toHaveTextContent("This pen's round is already finished.");

    roundStatus = "DONE";
    roundReadGate = null;
    gate.resolve();
    await settle();
    expect(within(document.body).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(document.body).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
  });

  it("drops the pen-finished note when another pen is picked, and a review there is not marked finished", async () => {
    const user = userEvent.setup();
    const { dialog } = await linkRound(user);
    await recordFirstSet(user, dialog);
    await within(dialog).findByTestId("health-chunk-next");
    refuseReview = { status: 400, detail: "No active animals match the given scope" };
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    expect(await within(dialog).findByTestId("health-round-finished")).toHaveAttribute("data-kind", "pen");

    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Foundation");
    await waitFor(() => expect(within(dialog).queryByTestId("health-round-finished")).not.toBeInTheDocument());

    // The other pen's review finds nobody either: that is a first review
    // there, so the server's refusal is shown, not "this pen is done".
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("alert");
    expect(within(dialog).queryByTestId("health-round-finished")).not.toBeInTheDocument();
    expect(previewBodies.at(-1)).toMatchObject({ bucket: "FOUNDATION", task_id: 12 });
  });

  it("names the vaccine in Telugu in the open-ended set note and says the round is finished in Telugu", async () => {
    component = "Enterotoxaemia (ET)";
    reportTotal = false;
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
    const et = te["taskGen.programme.et"] ?? "missing";

    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const progress = await within(dialog).findByTestId("health-chunk-progress");
    // The open-ended variant (no total from the server).
    expect(progress).toHaveTextContent("ఇవి కాకుండా ఇంకా మేకలు మిగిలి ఉన్నాయి");
    expect(progress).toHaveTextContent(et);
    expect(progress.textContent ?? "").not.toContain("Enterotoxaemia");

    await user.click(within(dialog).getByRole("button", { name: "250 మేకల కోసం నిర్ధారించండి" }));
    await within(dialog).findByTestId("health-chunk-next");

    refuseReview = {
      status: 409, detail: "Linked health task is not pending or compatible", code: "LIFECYCLE_CONFLICT",
    };
    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const finished = await within(dialog).findByTestId("health-round-finished");
    expect(finished).toHaveTextContent("ఈ దొడ్డి రౌండ్ ఇప్పటికే పూర్తయింది.");
    expect(finished.textContent ?? "").not.toMatch(/[A-Za-z]{3,}/);
  });
});
