/**
 * Health page: a herd round's pen recorded in reviewed sets (health-05,
 * be-health-cadence-7, x-performance-1).
 *
 * A review returns at most 250 animals. A pen with more animals still needing
 * the round's dose (300 does in Foundation, 400 male kids) used to get a 409
 * "split it into smaller reviewed sets" with no way to split, so the FMD, PPR,
 * ET + HS or deworming round could never be completed. The dialog now asks a
 * linked herd round for a partial review, says which set it is reviewing,
 * and after a set is recorded stays open, with the same event details, for
 * the next one.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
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

const herdTask: TaskOut = {
  id: 12, title: "Herd PPR round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-01-01T00:00:00Z", created_by_id: null, action_url: null,
};

/** 260 Breeding does still needing PPR: ids 1..260. */
const PEN = Array.from({ length: 260 }, (_, index) => index + 1);

describe("HealthPage herd round recorded in reviewed sets (health-05)", () => {
  let recordBodies: Record<string, unknown>[];
  let previewBodies: Record<string, unknown>[];
  let recorded: Set<number>;
  let countBeyondBound: boolean;

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    recorded = new Set();
    countBeyondBound = false;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        recordBodies.push(body);
        const ids = body.expected_animal_ids as number[];
        ids.forEach((id) => recorded.add(id));
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), {
          status: 201,
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Record<string, unknown>;
        previewBodies.push(target);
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
          matching_count: countBeyondBound ? null : remaining.length,
        };
        return HttpResponse.json(preview);
      }),
      http.get("/api/health/rounds/12", () => HttpResponse.json({
        task_id: 12, task_status: "PENDING", initialized: true,
        snapshot_at: "2026-11-20T05:00:00Z", required_components: ["PPR"],
        total_targets: 260, excluded_targets: 0, covered_targets: recorded.size,
        remaining_units: 260 - recorded.size, available_additions: 0, limit: 50, offset: 0,
        targets: [],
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

  it("keeps the dialog open after a set with more to come, and the next review records the rest", async () => {
    const { user, dialog } = await linkRound();
    await user.type(within(dialog).getByLabelText(/^Dose/), "1 ml");
    await user.type(within(dialog).getByLabelText(/^Total cost/), "2500");
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    await user.type(within(dialog).getByLabelText("Product lot/batch"), "PPR-LOT-7");

    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    expect(await within(dialog).findByTestId("health-chunk-progress")).toHaveTextContent(
      "Reviewing 250 of the 260 animals on this round's list in Breeding that still need PPR. "
        + "Record this set, then review the next one.",
    );
    expect(previewBodies).toEqual([{
      scope: "bucket", bucket: "BREEDING", task_id: 12, round_component: "PPR", allow_partial: true,
    }]);

    await user.click(within(dialog).getByRole("button", { name: "Confirm for 250 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "bucket", bucket: "BREEDING", task_id: 12, disease_target: "PPR", cost: 2500,
      expected_animal_ids: PEN.slice(0, 250),
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      "Health event recorded for 250 animals. More listed animals in this pen still need it.",
    ));

    // The dialog stays open for the next set, with every event detail kept.
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
    const note = await within(dialog).findByTestId("health-chunk-next");
    expect(note).toHaveTextContent(
      "Saved for 250 animals. More animals on this round's list in Breeding still need PPR: "
        + "review the next set.",
    );
    // One record books its total cost as one expense: the next set must not
    // book the same money again without anyone typing it.
    expect(within(dialog).getByLabelText(/^Total cost/)).toHaveValue("");
    expect(note).toHaveTextContent(
      "The cost box is empty again: enter only the next set's cost, "
        + "so the cost already saved is not booked twice.",
    );
    expect(within(dialog).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText(/^Dose/)).toHaveValue("1 ml");
    expect(within(dialog).getByLabelText("Product lot/batch")).toHaveValue("PPR-LOT-7");
    expect(pushMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();

    // The next review is the rest of the pen: it is the last set.
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("button", { name: "Confirm for 10 animals" });
    expect(within(dialog).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    expect(previewBodies[1]).toEqual(previewBodies[0]);
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 10 animals" }));

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    expect(recordBodies).toHaveLength(2);
    expect(recordBodies[1]).toMatchObject({
      task_id: 12, disease_target: "PPR", dose: "1 ml", product_lot: "PPR-LOT-7", cost: null,
      expected_animal_ids: PEN.slice(250),
    });
    expect(toast.success).toHaveBeenLastCalledWith("Health event recorded for 10 animals.");
  });

  it("names the set without a total when the pen holds more than the preview counts", async () => {
    countBeyondBound = true;
    const { user, dialog } = await linkRound();
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    expect(await within(dialog).findByTestId("health-chunk-progress")).toHaveTextContent(
      "Reviewing 250 of the animals on this round's list in Breeding that still need PPR; "
        + "more remain after this set. "
        + "Record this set, then review the next one.",
    );
  });

  it("drops the saved-set note when the operator moves to another pen", async () => {
    const { user, dialog } = await linkRound();
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 250 animals" }));
    const note = await within(dialog).findByTestId("health-chunk-next");
    // No cost was typed, so nothing was cleared.
    expect(note).not.toHaveTextContent("The cost box is empty again");

    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Foundation");
    expect(within(dialog).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
  });
});
