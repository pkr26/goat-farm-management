/**
 * health-04 independent verification (fe-health-screening-1), panel level.
 *
 * Enter in the shared "Reason for cohort change" field must run the one
 * cohort action it can mean and nothing else, and every unsaved cohort edit
 * must be reported so the health form can hold its immutable record write.
 * These cases cover what the implementer's tests leave open: a held key, a
 * second Enter while the exclusion is still on the wire, whether Enter's
 * default action is cancelled, a failed exclusion and its retry, the callback
 * identity changing between renders, the arrival picker after a saved
 * addition, a whitespace-only reason and a silent unmount.
 */

import type React from "react";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health", useSearchParams: () => new URLSearchParams() }));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function target(id: number, tag: string) {
  return {
    animal_id: id, animal_tag: tag, animal_status: "ACTIVE", current_bucket: "BREEDING",
    covered_components: [], earlier_dose_components: [], exclusion_reason: null,
    excluded_by_id: null, excluded_at: null, inclusion_reason: null,
    added_at: "2026-11-20T05:00:00Z",
  };
}

const round = {
  task_id: 42, task_status: "PENDING", initialized: true, snapshot_at: "2026-11-20T05:00:00Z",
  required_components: ["PPR"], total_targets: 2, excluded_targets: 0, covered_targets: 0,
  remaining_units: 2, available_additions: 0, limit: 50, offset: 0,
  targets: [target(3, "G-003"), target(4, "G-004")],
};

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((finish) => { resolve = finish; });
  return { promise, resolve };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

type Gate = { current: Promise<void> | null };

function withRequests(options: { exclusionGate?: Gate; failExclusions?: { count: number } } = {}) {
  const exclusions: unknown[] = [];
  const additions: unknown[] = [];
  server.use(
    http.get("/api/health/rounds/42", () => HttpResponse.json(round)),
    http.post("/api/health/rounds/42/exclusions", async ({ request }) => {
      exclusions.push(await request.json());
      if (options.exclusionGate?.current) await options.exclusionGate.current;
      if (options.failExclusions && options.failExclusions.count > 0) {
        options.failExclusions.count -= 1;
        return HttpResponse.json({ detail: "Health round changed; reload it" }, { status: 409 });
      }
      return HttpResponse.json(round);
    }),
    http.post("/api/health/rounds/42/targets", async ({ request }) => {
      additions.push(await request.json());
      return HttpResponse.json(round);
    }),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 31, tag_number: "NEW-31", name: null, current_bucket: "BREEDING" }],
      total: 1, limit: 50, offset: 0,
    })),
  );
  return { exclusions, additions };
}

function renderPanel(props: { onPendingChange?: (pending: boolean) => void } = {}) {
  const submitted = vi.fn((event: React.FormEvent) => event.preventDefault());
  const view = renderWithProviders(
    <form onSubmit={submitted}>
      <HealthRoundProgress taskId={42} component="PPR" onComponentChange={vi.fn()}
        onCohortChange={vi.fn()} {...props} />
      <button type="submit">Record the dose</button>
    </form>,
  );
  return { submitted, ...view };
}

const tick = (id: number) => screen.findByTestId(`round-target-${id}`);
const reasonBox = () => screen.getByTestId("round-reason");

describe("HealthRoundProgress Enter and pending edits, independent (health-04)", () => {
  it("never acts on a held (repeating) Enter, and the first press runs exactly one exclusion", async () => {
    const { exclusions, additions } = withRequests();
    const { submitted } = renderPanel();
    fireEvent.click(await tick(4));
    fireEvent.change(reasonBox(), { target: { value: "Sick - vet deferred" } });

    fireEvent.keyDown(reasonBox(), { key: "Enter", repeat: true });
    await settle();
    expect(exclusions).toEqual([]);

    fireEvent.keyDown(reasonBox(), { key: "Enter" });
    await waitFor(() => expect(exclusions).toEqual([{ animal_ids: [4], reason: "Sick - vet deferred" }]));
    await waitFor(() => expect(reasonBox()).toHaveValue(""));
    await settle();
    expect(exclusions).toHaveLength(1);
    expect(additions).toEqual([]);
    expect(submitted).not.toHaveBeenCalled();
  });

  it("sends one exclusion when Enter is pressed again while the first is still on the wire", async () => {
    const gate = deferred();
    const exclusionGate: Gate = { current: gate.promise };
    const { exclusions } = withRequests({ exclusionGate });
    renderPanel();
    fireEvent.click(await tick(4));
    fireEvent.change(reasonBox(), { target: { value: "Too young" } });
    fireEvent.keyDown(reasonBox(), { key: "Enter" });
    // hfu-12 re-baseline: the box is read-only, not disabled, while the
    // exclusion runs, so the focus the Enter came from stays in it.
    await waitFor(() => expect(reasonBox()).toHaveAttribute("readonly"));
    fireEvent.keyDown(reasonBox(), { key: "Enter" });
    fireEvent.click(screen.getByTestId("round-exclude"));
    gate.resolve();
    await waitFor(() => expect(reasonBox()).toHaveValue(""));
    await settle();
    expect(exclusions).toEqual([{ animal_ids: [4], reason: "Too young" }]);
  });

  it("cancels Enter's default action whenever it is not finishing an input-method word", async () => {
    withRequests();
    renderPanel();
    await tick(3);
    // Neither action ready: Enter is still swallowed.
    fireEvent.change(reasonBox(), { target: { value: "Checking" } });
    expect(fireEvent.keyDown(reasonBox(), { key: "Enter" })).toBe(false);
    // Both ready would be ambiguous: swallowed, nothing runs.
    fireEvent.click(await tick(3));
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: /NEW-31/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fireEvent.keyDown(reasonBox(), { key: "Enter" })).toBe(false);
    // Composition and ordinary keys keep their default behaviour.
    expect(fireEvent.keyDown(reasonBox(), { key: "Enter", isComposing: true })).toBe(true);
    expect(fireEvent.keyDown(reasonBox(), { key: "Enter", keyCode: 229 })).toBe(true);
    expect(fireEvent.keyDown(reasonBox(), { key: "a" })).toBe(true);
    expect(fireEvent.keyDown(reasonBox(), { key: "Tab" })).toBe(true);
  });

  it("keeps a failed exclusion pending and lets Enter retry it", async () => {
    const { exclusions } = withRequests({ failExclusions: { count: 1 } });
    const pending = vi.fn();
    const user = userEvent.setup();
    renderPanel({ onPendingChange: pending });
    await user.click(await tick(4));
    await user.type(reasonBox(), "  Sick, off feed  {Enter}");
    await waitFor(() => expect(exclusions).toHaveLength(1));
    expect(exclusions[0]).toEqual({ animal_ids: [4], reason: "Sick, off feed" });
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    // The edit survives the failure and is still reported as pending.
    expect(pending).toHaveBeenLastCalledWith(true);
    expect(await tick(4)).toBeChecked();
    expect(reasonBox()).toHaveValue("  Sick, off feed  ");

    await user.type(reasonBox(), "{Enter}");
    await waitFor(() => expect(exclusions).toHaveLength(2));
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(await tick(4)).not.toBeChecked();
  });

  it("keeps a whitespace-only reason from running anything while a tick stays pending", async () => {
    const { exclusions, additions } = withRequests();
    const pending = vi.fn();
    renderPanel({ onPendingChange: pending });
    fireEvent.click(await tick(4));
    fireEvent.change(reasonBox(), { target: { value: "   " } });
    fireEvent.keyDown(reasonBox(), { key: "Enter" });
    await settle();
    expect(exclusions).toEqual([]);
    expect(additions).toEqual([]);
    expect(pending).toHaveBeenLastCalledWith(true);
    expect(screen.getByTestId("round-exclude")).toBeDisabled();
  });

  it("reports to the latest onPendingChange after the parent re-renders with a new callback", async () => {
    withRequests();
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = renderPanel({ onPendingChange: first });
    await tick(4);
    rerender(
      <form onSubmit={(event) => event.preventDefault()}>
        <HealthRoundProgress taskId={42} component="PPR" onComponentChange={vi.fn()}
          onCohortChange={vi.fn()} onPendingChange={second} />
      </form>,
    );
    fireEvent.click(await tick(4));
    expect(second).toHaveBeenLastCalledWith(true);
    expect(first).not.toHaveBeenCalled();
  });

  it("resets the arrival picker after a saved addition and reports nothing pending", async () => {
    const { additions } = withRequests();
    const pending = vi.fn();
    const user = userEvent.setup();
    renderPanel({ onPendingChange: pending });
    await tick(3);
    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    const options = await screen.findAllByRole("option");
    // The withdraw choice is offered first, ahead of the herd.
    expect(options[0]).toHaveTextContent("— none —");
    await user.click(await screen.findByRole("option", { name: /NEW-31/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await user.type(reasonBox(), "Bought at Armoor shandy{Enter}");

    await waitFor(() =>
      expect(additions).toEqual([{ animal_ids: [31], reason: "Bought at Armoor shandy" }]));
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    expect(screen.getByRole("button", { name: "Animal to add" })).toHaveTextContent("Pick an animal");
    expect(screen.getByTestId("round-add")).toBeDisabled();
  });

  it("never sends the 'none' choice as an arrival and stays silent on unmount with nothing pending", async () => {
    const { additions } = withRequests();
    const pending = vi.fn();
    const user = userEvent.setup();
    const { unmount } = renderPanel({ onPendingChange: pending });
    await tick(3);
    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: "— none —" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(pending).toHaveBeenLastCalledWith(false);
    await user.type(reasonBox(), "No arrival{Enter}");
    await user.clear(reasonBox());
    await settle();
    expect(additions).toEqual([]);
    pending.mockClear();
    unmount();
    expect(pending).not.toHaveBeenCalled();
  });
});
