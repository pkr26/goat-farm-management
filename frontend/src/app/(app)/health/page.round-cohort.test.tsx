/**
 * Health page: the herd-round cohort editor and the immutable record write
 * (health-04, fe-health-screening-1).
 *
 * The round panel's one "Reason for cohort change" field serves both "Add a
 * new arrival" and "Exclude selected targets". It used to sit inside the
 * record <form>, so Enter there (or Go on an iPad keyboard) submitted the
 * form: with a reviewed snapshot the dialog recorded the dose for every
 * reviewed animal, including the goat being excluded, and from an unreviewed
 * form two Enters did the same. Health events cannot be edited or deleted.
 * A pending cohort edit must instead drop the reviewed snapshot and hold the
 * record button until the edit is saved or cleared.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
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

// hfu-12 re-baseline: the round panel repeats this hint beside Add and Exclude
// (round-pending-note), so a dialog-wide getByText finds two: the footer's
// copy is checked by its test id.
const HINT = "Finish or clear the change to the round list before recording.";

const herdTask: TaskOut = {
  id: 12, title: "Herd PPR round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-01-01T00:00:00Z", created_by_id: null, action_url: null,
};

function roundTarget(id: number, tag: string, excluded: string | null = null) {
  return {
    animal_id: id, animal_tag: tag, animal_status: "ACTIVE", current_bucket: "BREEDING",
    covered_components: [], earlier_dose_components: [], exclusion_reason: excluded,
    excluded_by_id: excluded ? 1 : null, excluded_at: excluded ? "2026-11-26T05:00:00Z" : null,
    inclusion_reason: null, added_at: "2026-11-20T05:00:00Z",
  };
}

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((finish) => { resolve = finish; });
  return { promise, resolve };
}

describe("HealthPage herd-round cohort edits (health-04)", () => {
  let recordBodies: Record<string, unknown>[];
  let previewBodies: Record<string, unknown>[];
  let exclusionBodies: Record<string, unknown>[];
  let excluded: string | null;
  let exclusionGate: Promise<void> | null;
  let recordGate: Promise<void> | null;

  beforeEach(() => {
    recordBodies = [];
    previewBodies = [];
    exclusionBodies = [];
    excluded = null;
    exclusionGate = null;
    recordGate = null;
    const round = () => ({
      task_id: 12, task_status: "PENDING", initialized: true, snapshot_at: "2026-11-20T05:00:00Z",
      required_components: ["PPR"], total_targets: 2, excluded_targets: excluded ? 1 : 0,
      covered_targets: 0, remaining_units: excluded ? 1 : 2, available_additions: 0,
      limit: 50, offset: 0,
      targets: [roundTarget(3, "G-003"), roundTarget(4, "G-004", excluded)],
    });
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events", async ({ request }) => {
        recordBodies.push((await request.json()) as Record<string, unknown>);
        if (recordGate) await recordGate;
        return HttpResponse.json([], { status: 201 });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Record<string, unknown>;
        previewBodies.push(target);
        const ids = excluded ? [3] : [3, 4];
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
      http.post("/api/health/rounds/12/exclusions", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        exclusionBodies.push(body);
        if (exclusionGate) await exclusionGate;
        excluded = String(body.reason);
        return HttpResponse.json(round());
      }),
      http.get("/api/health/animals", () => HttpResponse.json({
        animals: [{ id: 31, tag_number: "NEW-31", name: null, current_bucket: "BREEDING" }],
        total: 1, limit: 50, offset: 0,
      })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [herdTask], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(herdTask)),
    );
  });

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  /** Opens the record dialog with the herd PPR round linked for Breeding. */
  async function linkRound() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Herd PPR round/);
    fireEvent.change(await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } });
    return { user, dialog };
  }

  const tickBox = (dialog: HTMLElement, tag: string) =>
    within(dialog).findByRole("checkbox", { name: `Select ${tag} for exclusion` });
  const reasonBox = (dialog: HTMLElement) =>
    within(dialog).getByRole("textbox", { name: "Reason for cohort change" });

  it("excludes the goat on Enter after a review instead of recording it as vaccinated", async () => {
    const gate = deferred();
    exclusionGate = gate.promise;
    const { user, dialog } = await linkRound();
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });

    await user.click(await tickBox(dialog, "G-004"));
    await user.type(reasonBox(dialog), "Sick - vet deferred{Enter}");
    // Let anything the Enter started reach the server.
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(recordBodies).toEqual([]);
    expect(exclusionBodies).toEqual([{ animal_ids: [4], reason: "Sick - vet deferred" }]);
    // The reviewed snapshot is gone and the record waits for the exclusion.
    expect(within(dialog).queryByRole("button", { name: /Confirm for/ })).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeDisabled();
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);

    gate.resolve();
    // Once the exclusion is saved, recording needs a fresh review.
    await waitFor(() => expect(reasonBox(dialog)).toHaveValue(""));
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeEnabled());
    expect(within(dialog).queryByText(HINT)).not.toBeInTheDocument();
    expect(recordBodies).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
  });

  it("never reviews and records from two Enters in the reason field of an unreviewed form", async () => {
    const { user, dialog } = await linkRound();
    await user.click(await tickBox(dialog, "G-004"));
    await user.type(reasonBox(dialog), "Too young for PPR{Enter}");
    await waitFor(() => expect(exclusionBodies.length + previewBodies.length).toBeGreaterThan(0));
    // Let whichever request the first Enter started settle before the second.
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: /Review target animals|Confirm for 2 animals/ }))
        .toBeEnabled());
    await user.type(reasonBox(dialog), "{Enter}");
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(recordBodies).toEqual([]);
    expect(previewBodies).toEqual([]);
    expect(exclusionBodies).toEqual([{ animal_ids: [4], reason: "Too young for PPR" }]);
  });

  it("clears the reviewed snapshot on every cohort edit and releases the record when the edit is cleared", async () => {
    const { user, dialog } = await linkRound();
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });

    // Ticking a target drops the reviewed snapshot and holds the record.
    await user.click(await tickBox(dialog, "G-004"));
    expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeDisabled();
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);
    await user.click(await tickBox(dialog, "G-004"));
    expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeEnabled();

    // A reason alone is a pending edit.
    await user.type(reasonBox(dialog), "Lame");
    expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeDisabled();
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);
    await user.clear(reasonBox(dialog));
    const record = within(dialog).getByRole("button", { name: "Review target animals" });
    expect(record).toBeEnabled();
    expect(within(dialog).queryByText(HINT)).not.toBeInTheDocument();

    // A chosen arrival is a pending edit too.
    await user.click(within(dialog).getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: /NEW-31/ }));
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeDisabled());
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);

    // Enter in another record field cannot submit while the edit is pending.
    await user.type(within(dialog).getByLabelText(/^Dose/), "1 ml{Enter}");
    // Nor can a submit that bypasses the disabled button.
    fireEvent.submit(within(dialog).getByLabelText(/^Dose/).closest("form")!);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(previewBodies).toHaveLength(1);
    expect(recordBodies).toEqual([]);

    // The arrival can be withdrawn, which releases the record for a review.
    await user.click(within(dialog).getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: "— none —" }));
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeEnabled());
    expect(within(dialog).queryByText(HINT)).not.toBeInTheDocument();
  });

  it("keeps the round panel outside the record form and locks it while the dose is being written", async () => {
    const gate = deferred();
    recordGate = gate.promise;
    const { user, dialog } = await linkRound();
    const form = within(dialog).getByRole("button", { name: "Review target animals" }).closest("form")!;
    expect(form).not.toContainElement(reasonBox(dialog));
    expect(form).not.toContainElement(
      within(dialog).getByRole("combobox", { name: "Component being recorded" }));

    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 2 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ task_id: 12, expected_animal_ids: [3, 4] });

    // The write is in flight: no cohort control may change under it.
    expect(reasonBox(dialog)).toBeDisabled();
    expect(await tickBox(dialog, "G-004")).toBeDisabled();
    expect(within(dialog).getByRole("combobox", { name: "Component being recorded" })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Animal to add" })).toBeDisabled();
    gate.resolve();
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
  });
});
