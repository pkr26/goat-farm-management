/**
 * hfu-12: the herd-round panel's cohort editor, polished.
 *
 * - A ticked box was disabled once its target was excluded (by another
 *   device) or the round closed, and the selection was never pruned: the
 *   pending flag stayed true, the record button stayed blocked, and Exclude
 *   got a 409 "Round exclusion is already recorded". A refetch now drops
 *   the ticks it can see are moot, a closed round clears every edit, and a
 *   selection on other pages of the list can be cleared from any page.
 * - The record button's "finish or clear the change" hint sat in the
 *   dialog's footer, far below this panel: the panel now says it too, next
 *   to Add and Exclude.
 * - An Enter-triggered action disabled the reason box while it ran, and a
 *   browser moves focus off a disabled control (the focus fixup rule): the
 *   operator lost their place. The box is read-only instead while the
 *   panel's own change runs.
 */

import type React from "react";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health", useSearchParams: () => new URLSearchParams() }));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const HINT = "Finish or clear the change to the round list before recording.";

function target(id: number, tag: string, exclusion: string | null = null) {
  return {
    animal_id: id, animal_tag: tag, animal_status: "ACTIVE", current_bucket: "FOUNDATION",
    covered_components: [], earlier_dose_components: [], exclusion_reason: exclusion,
    excluded_by_id: exclusion ? 2 : null, excluded_at: exclusion ? "2026-12-08T05:00:00Z" : null,
    inclusion_reason: null, added_at: "2026-12-01T05:00:00Z",
  };
}

type RoundState = { status: string; excluded: Set<number> };

function roundBody(state: RoundState, ids: number[], extra: Record<string, unknown> = {}) {
  return {
    task_id: 42, task_status: state.status, initialized: true, snapshot_at: "2026-12-01T05:00:00Z",
    required_components: ["PPR"], total_targets: ids.length, excluded_targets: state.excluded.size,
    covered_targets: 0, remaining_units: ids.length - state.excluded.size, available_additions: 0,
    limit: 50, offset: 0,
    targets: ids.map((id) => target(id, `GOAT-${id}`, state.excluded.has(id) ? "Lame, vet said wait" : null)),
    ...extra,
  };
}

function withRound(ids: number[] = [8, 9]) {
  const state: RoundState = { status: "PENDING", excluded: new Set() };
  const exclusions: unknown[] = [];
  server.use(
    http.get("/api/health/rounds/42", () => HttpResponse.json(roundBody(state, ids))),
    http.post("/api/health/rounds/42/exclusions", async ({ request }) => {
      const body = (await request.json()) as { animal_ids: number[] };
      exclusions.push(body);
      body.animal_ids.forEach((id) => state.excluded.add(id));
      return HttpResponse.json(roundBody(state, ids));
    }),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 31, tag_number: "NEW-31", name: null, current_bucket: "FOUNDATION" }],
      total: 1, limit: 50, offset: 0,
    })),
  );
  return { state, exclusions };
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

const tick = (tag: string) => screen.findByRole("checkbox", { name: `Select ${tag} for exclusion` });
const reasonBox = () => screen.getByRole("textbox", { name: "Reason for cohort change" });

describe("a tick the server made moot is dropped (hfu-12)", () => {
  it("drops a ticked target another device excluded, so nothing is left pending", async () => {
    const { state } = withRound();
    const pending = vi.fn();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    fireEvent.click(await tick("GOAT-8"));
    expect(pending).toHaveBeenLastCalledWith(true);

    // Another device excludes GOAT-8; the panel refetches.
    state.excluded.add(8);
    await queryClient.invalidateQueries();

    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    expect(await tick("GOAT-8")).not.toBeChecked();
    // Its exclusion is on the row, and its box is locked like any excluded row.
    expect(screen.getByText("Exclusion reason: Lame, vet said wait")).toBeInTheDocument();
    expect(await tick("GOAT-8")).toBeDisabled();
    expect(screen.queryByTestId("round-pending-note")).not.toBeInTheDocument();
  });

  it("keeps a tick the refetch still lists as open", async () => {
    withRound();
    const pending = vi.fn();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    fireEvent.click(await tick("GOAT-9"));
    await queryClient.invalidateQueries();
    await screen.findByText("GOAT-9");
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(await tick("GOAT-9")).toBeChecked();
    expect(pending).toHaveBeenLastCalledWith(true);
  });

  it("clears every tick, the chosen arrival and the reason once the round is no longer pending", async () => {
    const { state } = withRound();
    const pending = vi.fn();
    const user = userEvent.setup();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    await user.click(await tick("GOAT-8"));
    await user.type(reasonBox(), "Sick");
    expect(pending).toHaveBeenLastCalledWith(true);

    // The round is finished elsewhere: its add/exclude controls go away, so
    // an edit left behind could never be cleared.
    state.status = "DONE";
    await queryClient.invalidateQueries();

    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    expect(screen.queryByRole("textbox", { name: "Reason for cohort change" })).not.toBeInTheDocument();
    expect(await tick("GOAT-8")).not.toBeChecked();
    expect(await tick("GOAT-8")).toBeDisabled();
    expect(screen.queryByTestId("round-pending-note")).not.toBeInTheDocument();
  });

  it("reads the round again after Exclude is refused as already recorded, and drops the moot tick", async () => {
    const { state } = withRound();
    server.use(http.post("/api/health/rounds/42/exclusions", () => {
      // Another device excluded GOAT-8 with its own reason first.
      state.excluded.add(8);
      return HttpResponse.json(
        { detail: "Round exclusion is already recorded", code: "STALE_STATE_CONFLICT" },
        { status: 409 },
      );
    }));
    const pending = vi.fn();
    const user = userEvent.setup();
    renderPanel({ onPendingChange: pending });
    await user.click(await tick("GOAT-8"));
    await user.type(reasonBox(), "Sick");
    await user.click(screen.getByTestId("round-exclude"));

    await screen.findByRole("alert");
    await waitFor(() => expect(screen.getByText("Exclusion reason: Lame, vet said wait")).toBeInTheDocument());
    expect(await tick("GOAT-8")).not.toBeChecked();
    // The typed reason stays (a change the operator can still clear).
    expect(reasonBox()).toHaveValue("Sick");
    expect(pending).toHaveBeenLastCalledWith(true);
    await user.clear(reasonBox());
    expect(pending).toHaveBeenLastCalledWith(false);
  });

  it("drops a chosen arrival when the round closes", async () => {
    const { state } = withRound();
    const pending = vi.fn();
    const user = userEvent.setup();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    await tick("GOAT-8");
    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: /NEW-31/ }));
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(true));

    state.status = "SKIPPED";
    await queryClient.invalidateQueries();
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
  });
});

describe("a selection on another page of the list (hfu-12)", () => {
  /** 60 targets: GOAT-1..GOAT-50 on the first page, GOAT-51..GOAT-60 on the second. */
  function withPagedRound() {
    const ids = Array.from({ length: 60 }, (_, index) => index + 1);
    const state: RoundState = { status: "PENDING", excluded: new Set() };
    server.use(
      http.get("/api/health/rounds/42", ({ request }) => {
        const offset = Number(new URL(request.url).searchParams.get("offset") ?? 0);
        return HttpResponse.json({
          ...roundBody(state, ids), offset,
          targets: roundBody(state, ids).targets.slice(offset, offset + 50),
        });
      }),
    );
    return state;
  }

  it("says how many are ticked and clears them from a page that does not show them", async () => {
    withPagedRound();
    const pending = vi.fn();
    const user = userEvent.setup();
    renderPanel({ onPendingChange: pending });
    await tick("GOAT-1");
    expect(screen.queryByTestId("round-selection-summary")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(await tick("GOAT-55"));
    // The tick is on this page: no summary needed.
    expect(screen.queryByTestId("round-selection-summary")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await tick("GOAT-1");

    const summary = screen.getByTestId("round-selection-summary");
    expect(summary).toHaveTextContent("1 animal ticked, on another page of this list.");
    // Exclude still waits for a reason, and the record waits for the tick.
    expect(pending).toHaveBeenLastCalledWith(true);
    await user.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(pending).toHaveBeenLastCalledWith(false);
    expect(screen.queryByTestId("round-selection-summary")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await tick("GOAT-55")).not.toBeChecked();
  });

  it("counts every tick once some are on another page", async () => {
    withPagedRound();
    const user = userEvent.setup();
    renderPanel();
    await user.click(await tick("GOAT-2"));
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(await tick("GOAT-51"));
    await user.click(await tick("GOAT-52"));
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await tick("GOAT-2");
    expect(screen.getByTestId("round-selection-summary")).toHaveTextContent(
      "3 animals ticked across the pages of this list.");
  });

  it("keeps a tick on another page when the page on screen is only part of the list", async () => {
    const state = withPagedRound();
    const pending = vi.fn();
    const user = userEvent.setup();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    await tick("GOAT-1");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(await tick("GOAT-55"));
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await tick("GOAT-1");
    state.excluded.add(3);
    await queryClient.invalidateQueries();
    await waitFor(() => expect(screen.getByText("Exclusion reason: Lame, vet said wait")).toBeInTheDocument());
    expect(pending).toHaveBeenLastCalledWith(true);
    expect(screen.getByTestId("round-selection-summary")).toBeInTheDocument();
  });
});

describe("the pending hint inside the panel (hfu-12)", () => {
  it("says the change must be finished or cleared, next to Add and Exclude, while it is pending", async () => {
    withRound();
    const user = userEvent.setup();
    renderPanel();
    await tick("GOAT-8");
    expect(screen.queryByTestId("round-pending-note")).not.toBeInTheDocument();

    await user.click(await tick("GOAT-8"));
    const note = screen.getByTestId("round-pending-note");
    expect(note).toHaveTextContent(HINT);
    // It sits with the panel's own actions.
    expect(note.parentElement).toContainElement(screen.getByTestId("round-exclude"));

    await user.click(await tick("GOAT-8"));
    expect(screen.queryByTestId("round-pending-note")).not.toBeInTheDocument();
    await user.type(reasonBox(), "Lame");
    expect(screen.getByTestId("round-pending-note")).toHaveTextContent(HINT);
  });
});

describe("focus after an Enter-triggered change (hfu-12)", () => {
  /** A browser moves focus off a control that becomes disabled (the HTML
   *  focus fixup rule); jsdom does not, and its blur() ignores a disabled
   *  element. Emulate it with a focus sink, so the test sees what the
   *  operator gets. */
  let stopFixup: (() => void) | null = null;
  function emulateFocusFixup() {
    const sink = document.createElement("div");
    sink.tabIndex = -1;
    sink.dataset.testid = "focus-fixup-sink";
    document.body.appendChild(sink);
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        const element = record.target as HTMLElement;
        if (element === document.activeElement && element.hasAttribute("disabled")) sink.focus();
      }
    });
    observer.observe(document.body, { attributes: true, attributeFilter: ["disabled"], subtree: true });
    stopFixup = () => {
      observer.disconnect();
      sink.remove();
    };
  }
  afterEach(() => {
    stopFixup?.();
    stopFixup = null;
  });

  it("keeps the reason box focused through an exclusion run from Enter", async () => {
    const { exclusions } = withRound();
    emulateFocusFixup();
    const user = userEvent.setup();
    renderPanel();
    await user.click(await tick("GOAT-8"));
    await user.type(reasonBox(), "Sick - vet deferred{Enter}");
    await waitFor(() => expect(exclusions).toEqual([{ animal_ids: [8], reason: "Sick - vet deferred" }]));
    await waitFor(() => expect(reasonBox()).toHaveValue(""));
    expect(document.activeElement).toBe(reasonBox());
    // The next reason can be typed straight away.
    await user.keyboard("Lame");
    expect(reasonBox()).toHaveValue("Lame");
  });

  it("is read-only, not disabled, while the panel's own change runs", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const { state } = withRound();
    server.use(http.post("/api/health/rounds/42/exclusions", async () => {
      await gate;
      state.excluded.add(8);
      return HttpResponse.json(roundBody(state, [8, 9]));
    }));
    const user = userEvent.setup();
    renderPanel();
    await user.click(await tick("GOAT-8"));
    await user.type(reasonBox(), "Sick{Enter}");
    await waitFor(() => expect(reasonBox()).toHaveAttribute("readonly"));
    expect(reasonBox()).toBeEnabled();
    // Typing cannot change the reason under the request.
    await user.keyboard("x");
    expect(reasonBox()).toHaveValue("Sick");
    release();
    await waitFor(() => expect(reasonBox()).not.toHaveAttribute("readonly"));
  });
});
