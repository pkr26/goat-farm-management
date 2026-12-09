/**
 * hfu-12 independent verification, panel level (the herd-round cohort editor).
 *
 * What the implementer's own tests leave open:
 * - a refetch that makes ONE of several ticks moot: only that one drops, and
 *   Exclude then sends the open ones only (never the id the server refuses);
 * - a tick that is no longer a target at all (the whole list on one page);
 * - health-fu-05's "also stops" warning follows the pruned selection;
 * - a tick on another page, excluded there by another device, drops once its
 *   own page is read;
 * - a refetch that leaves the ticks alone, or closes a round with no edit,
 *   reports nothing (a spurious report drops the dialog's reviewed set);
 * - an Exclude refused because the round closed re-reads it and clears the
 *   edit for good;
 * - Clear selection waits while a change is on the wire;
 * - focus stays in the reason box through an Enter-triggered addition and a
 *   refused exclusion, and the record write still disables the box;
 * - the Telugu screen: the ticked count, Clear selection and the in-panel note.
 */

import type React from "react";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health", useSearchParams: () => new URLSearchParams() }));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const HINT = "Finish or clear the change to the round list before recording.";

type RoundState = {
  status: string;
  excluded: Set<number>;
  /** Target ids the round still lists (an id taken off is no longer a target). */
  ids: number[];
  components: string[];
  covered: Record<number, string[]>;
};

function target(state: RoundState, id: number) {
  const exclusion = state.excluded.has(id) ? "Vet said wait" : null;
  return {
    animal_id: id, animal_tag: `GOAT-${id}`, animal_status: "ACTIVE", current_bucket: "BREEDING",
    covered_components: state.covered[id] ?? [], earlier_dose_components: [],
    exclusion_reason: exclusion, excluded_by_id: exclusion ? 2 : null,
    excluded_at: exclusion ? "2026-12-08T05:00:00Z" : null,
    inclusion_reason: null, added_at: "2026-12-01T05:00:00Z",
  };
}

function roundBody(state: RoundState, offset = 0, limit = 50) {
  const coveredTargets = Object.values(state.covered)
    .filter((items) => items.length === state.components.length).length;
  return {
    task_id: 42, task_status: state.status, initialized: true, snapshot_at: "2026-12-01T05:00:00Z",
    required_components: state.components, total_targets: state.ids.length,
    excluded_targets: state.excluded.size, covered_targets: coveredTargets,
    remaining_units: (state.ids.length - state.excluded.size) * state.components.length,
    available_additions: 0, limit, offset,
    targets: state.ids.slice(offset, offset + limit).map((id) => target(state, id)),
  };
}

type Requests = { exclusions: unknown[]; additions: unknown[] };

function withRound(
  ids: number[] = [8, 9],
  options: { components?: string[]; exclusionGate?: { current: Promise<void> | null } } = {},
) {
  const state: RoundState = {
    status: "PENDING", excluded: new Set(), ids, components: options.components ?? ["PPR"], covered: {},
  };
  const requests: Requests = { exclusions: [], additions: [] };
  server.use(
    http.get("/api/health/rounds/42", ({ request }) => {
      const url = new URL(request.url);
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 100);
      return HttpResponse.json(roundBody(state, offset, limit));
    }),
    http.post("/api/health/rounds/42/exclusions", async ({ request }) => {
      const body = (await request.json()) as { animal_ids: number[] };
      requests.exclusions.push(body);
      if (options.exclusionGate?.current) await options.exclusionGate.current;
      body.animal_ids.forEach((id) => state.excluded.add(id));
      return HttpResponse.json(roundBody(state));
    }),
    http.post("/api/health/rounds/42/targets", async ({ request }) => {
      const body = (await request.json()) as { animal_ids: number[] };
      requests.additions.push(body);
      state.ids = [...state.ids, ...body.animal_ids].sort((a, b) => a - b);
      return HttpResponse.json(roundBody(state));
    }),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 31, tag_number: "NEW-31", name: null, current_bucket: "BREEDING" }],
      total: 1, limit: 50, offset: 0,
    })),
  );
  return { state, requests };
}

function renderPanel(props: { onPendingChange?: (pending: boolean) => void; disabled?: boolean } = {},
  wrap: (ui: React.ReactElement) => React.ReactElement = (ui) => ui) {
  const submitted = vi.fn((event: React.FormEvent) => event.preventDefault());
  const view = renderWithProviders(wrap(
    <form onSubmit={submitted}>
      <HealthRoundProgress taskId={42} component="PPR" onComponentChange={vi.fn()}
        onCohortChange={vi.fn()} {...props} />
      <button type="submit">Record the dose</button>
    </form>,
  ));
  return { submitted, ...view };
}

const tick = (id: number) => screen.findByTestId(`round-target-${id}`);
const reasonBox = () => screen.getByTestId("round-reason");
const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((finish) => { resolve = finish; });
  return { promise, resolve };
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("pruning ticks on a fresh copy of the round, independent (hfu-12)", () => {
  it("drops only the tick another device excluded, and Exclude then sends the open ones only", async () => {
    const { state, requests } = withRound([8, 9, 10]);
    const pending = vi.fn();
    const user = userEvent.setup();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    await user.click(await tick(8));
    await user.click(await tick(9));

    state.excluded.add(8);
    await queryClient.invalidateQueries();
    await waitFor(() => expect(screen.getByText("Exclusion reason: Vet said wait")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByTestId("round-target-8")).not.toBeChecked());
    expect(screen.getByTestId("round-target-9")).toBeChecked();
    // GOAT-9 is still ticked: the record keeps waiting.
    expect(pending).toHaveBeenLastCalledWith(true);

    await user.type(reasonBox(), "Lame");
    await user.click(screen.getByTestId("round-exclude"));
    await waitFor(() => expect(requests.exclusions).toEqual([{ animal_ids: [9], reason: "Lame" }]));
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("drops a tick the round no longer lists when its one page is the whole list", async () => {
    const { state } = withRound([8, 9]);
    const pending = vi.fn();
    const user = userEvent.setup();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    await user.click(await tick(9));
    expect(pending).toHaveBeenLastCalledWith(true);

    state.ids = [8];
    await queryClient.invalidateQueries();
    await waitFor(() => expect(screen.queryByTestId("round-target-9")).not.toBeInTheDocument());
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    // No "ticked on another page" left behind for an animal that is gone.
    expect(screen.queryByTestId("round-selection-summary")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-pending-note")).not.toBeInTheDocument();
    expect(screen.getByTestId("round-exclude")).toBeDisabled();
  });

  it("takes the pruned animal out of the 'also stops' and 'all doses' warnings", async () => {
    const { state } = withRound([8, 9], { components: ["PPR", "FMD"] });
    const user = userEvent.setup();
    const { queryClient } = renderPanel();
    await user.click(await tick(8));
    expect(screen.getByTestId("round-exclude-also-stops-8")).toHaveTextContent(
      "Excluding GOAT-8 also stops this round asking for PPR, FMD.");
    expect(screen.getByTestId("round-exclude-all-doses")).toBeInTheDocument();

    state.excluded.add(8);
    await queryClient.invalidateQueries();
    await waitFor(() => expect(screen.queryByTestId("round-exclude-also-stops")).not.toBeInTheDocument());
    expect(screen.queryByTestId("round-exclude-all-doses")).not.toBeInTheDocument();
    expect(screen.getByTestId("round-target-8")).not.toBeChecked();
  });

  it("drops a tick on another page once that page is read and shows it excluded", async () => {
    const ids = Array.from({ length: 60 }, (_, index) => index + 1);
    const { state } = withRound(ids);
    const pending = vi.fn();
    const user = userEvent.setup();
    renderPanel({ onPendingChange: pending });
    await tick(1);
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(await tick(55));
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await tick(1);
    expect(screen.getByTestId("round-selection-summary")).toHaveTextContent(
      "1 animal ticked, on another page of this list.");

    // Another device excludes GOAT-55; page 1 cannot tell, page 2 can.
    state.excluded.add(55);
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(screen.getByText("Exclusion reason: Vet said wait")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByTestId("round-target-55")).not.toBeChecked());
    expect(screen.getByTestId("round-target-55")).toBeDisabled();
    expect(pending).toHaveBeenLastCalledWith(false);
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await tick(1);
    expect(screen.queryByTestId("round-selection-summary")).not.toBeInTheDocument();
  });

  it("reports nothing when a fresh copy leaves every tick open", async () => {
    const { state } = withRound([8, 9]);
    const pending = vi.fn();
    const user = userEvent.setup();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    await user.click(await tick(8));
    const reports = pending.mock.calls.length;

    // Another device records GOAT-9's PPR: the round changes, the tick does not.
    state.covered[9] = ["PPR"];
    await queryClient.invalidateQueries();
    await waitFor(() => expect(screen.getByText(/Recorded components: PPR/)).toBeInTheDocument());
    await settle();
    expect(pending.mock.calls.length).toBe(reports);
    expect(screen.getByTestId("round-target-8")).toBeChecked();
  });

  it("reports nothing when the round closes with no edit in progress", async () => {
    const { state } = withRound([8, 9]);
    const pending = vi.fn();
    const { queryClient } = renderPanel({ onPendingChange: pending });
    await tick(8);
    state.status = "DONE";
    await queryClient.invalidateQueries();
    await waitFor(() => expect(screen.queryByTestId("round-reason")).not.toBeInTheDocument());
    await settle();
    expect(pending).not.toHaveBeenCalled();
  });

  it("clears the edit for good when Exclude is refused because the round closed", async () => {
    const { state } = withRound([8, 9]);
    server.use(http.post("/api/health/rounds/42/exclusions", () => {
      state.status = "DONE";
      return HttpResponse.json(
        { detail: "Only a pending health round can change", code: "LIFECYCLE_CONFLICT" },
        { status: 409 },
      );
    }));
    const pending = vi.fn();
    const user = userEvent.setup();
    renderPanel({ onPendingChange: pending });
    await user.click(await tick(8));
    await user.type(reasonBox(), "Sick");
    await user.click(screen.getByTestId("round-exclude"));

    await screen.findByRole("alert");
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    expect(screen.queryByTestId("round-reason")).not.toBeInTheDocument();
    expect(screen.getByTestId("round-target-8")).not.toBeChecked();
    expect(screen.getByTestId("round-target-8")).toBeDisabled();
    expect(screen.queryByTestId("round-pending-note")).not.toBeInTheDocument();
  });

  it("keeps Clear selection waiting while an exclusion is on the wire", async () => {
    const gate = deferred();
    const exclusionGate = { current: gate.promise as Promise<void> | null };
    const ids = Array.from({ length: 60 }, (_, index) => index + 1);
    const { requests } = withRound(ids, { exclusionGate });
    const user = userEvent.setup();
    renderPanel();
    await tick(1);
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(await tick(52));
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await user.click(await tick(2));
    await user.type(reasonBox(), "Vet deferred");
    await user.click(screen.getByTestId("round-exclude"));
    await waitFor(() => expect(requests.exclusions).toHaveLength(1));
    expect(requests.exclusions[0]).toEqual({ animal_ids: [52, 2], reason: "Vet deferred" });
    expect(screen.getByTestId("round-clear-selection")).toBeDisabled();

    exclusionGate.current = null;
    gate.resolve();
    await waitFor(() => expect(screen.queryByTestId("round-selection-summary")).not.toBeInTheDocument());
  });
});

describe("focus after an Enter-triggered change, independent (hfu-12)", () => {
  /** A browser moves focus off a control that becomes disabled (the HTML
   *  focus fixup rule); jsdom does not. Emulated with a focus sink. */
  let stopFixup: (() => void) | null = null;
  function emulateFocusFixup() {
    const sink = document.createElement("div");
    sink.tabIndex = -1;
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

  it("keeps the reason box focused through an addition run from Enter", async () => {
    const { requests } = withRound([8, 9]);
    emulateFocusFixup();
    const user = userEvent.setup();
    renderPanel();
    await tick(8);
    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: /NEW-31/ }));
    await user.click(reasonBox());
    await user.keyboard("Born here, missed{Enter}");
    await waitFor(() => expect(requests.additions).toEqual([{ animal_ids: [31], reason: "Born here, missed" }]));
    await waitFor(() => expect(reasonBox()).toHaveValue(""));
    expect(document.activeElement).toBe(reasonBox());
  });

  it("keeps the reason box focused, with its text, when an exclusion run from Enter is refused", async () => {
    withRound([8, 9]);
    server.use(http.post("/api/health/rounds/42/exclusions", () => HttpResponse.json(
      { detail: "Health round changed; reload it" }, { status: 409 })));
    emulateFocusFixup();
    const user = userEvent.setup();
    renderPanel();
    await user.click(await tick(8));
    await user.type(reasonBox(), "Sick{Enter}");
    await screen.findByRole("alert");
    expect(document.activeElement).toBe(reasonBox());
    expect(reasonBox()).toHaveValue("Sick");
    expect(reasonBox()).not.toHaveAttribute("readonly");
  });

  it("is still disabled while the dialog's record write runs", async () => {
    withRound([8, 9]);
    renderPanel({ disabled: true });
    await tick(8);
    expect(reasonBox()).toBeDisabled();
    expect(screen.getByTestId("round-target-8")).toBeDisabled();
  });

  it("ignores Enter while the panel's own change runs, so one exclusion is sent", async () => {
    const gate = deferred();
    const exclusionGate = { current: gate.promise as Promise<void> | null };
    const { requests } = withRound([8, 9], { exclusionGate });
    renderPanel();
    fireEvent.click(await tick(8));
    fireEvent.change(reasonBox(), { target: { value: "Sick" } });
    fireEvent.keyDown(reasonBox(), { key: "Enter" });
    await waitFor(() => expect(reasonBox()).toHaveAttribute("readonly"));
    fireEvent.keyDown(reasonBox(), { key: "Enter" });
    fireEvent.change(reasonBox(), { target: { value: "Sick again" } });
    exclusionGate.current = null;
    gate.resolve();
    await waitFor(() => expect(reasonBox()).not.toHaveAttribute("readonly"));
    await settle();
    expect(requests.exclusions).toEqual([{ animal_ids: [8], reason: "Sick" }]);
  });
});

describe("the Telugu screen, independent (hfu-12)", () => {
  const telugu = (ui: React.ReactElement) => <LanguageProvider>{ui}</LanguageProvider>;

  it("says how many are ticked, offers to clear them, and repeats the pending hint in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const ids = Array.from({ length: 60 }, (_, index) => index + 1);
    withRound(ids);
    const user = userEvent.setup();
    renderPanel({}, telugu);
    await tick(1);
    await user.click(screen.getByRole("button", { name: te["pagination.next"] }));
    await user.click(await tick(51));
    await user.click(screen.getByRole("button", { name: te["pagination.previous"] }));
    await tick(1);
    expect(screen.getByTestId("round-selection-summary")).toHaveTextContent(
      "ఈ లిస్టులో వేరే పేజీలో ఉన్న 1 మేకను ఎంచుకున్నారు.");
    expect(screen.getByTestId("round-pending-note")).toHaveTextContent(
      te["health.round.finishPendingChange"] ?? "missing");

    await user.click(screen.getByRole("button", { name: te["pagination.next"] }));
    await user.click(await tick(52));
    await user.click(screen.getByRole("button", { name: te["pagination.previous"] }));
    await tick(1);
    expect(screen.getByTestId("round-selection-summary")).toHaveTextContent(
      "ఈ లిస్టులో అన్ని పేజీల్లో కలిపి 2 మేకలను ఎంచుకున్నారు.");
    expect(screen.getByTestId("round-selection-summary").textContent ?? "").not.toMatch(/[A-Za-z]{3,}/);

    await user.click(screen.getByRole("button", { name: "ఎంపిక తీసేయండి" }));
    expect(screen.queryByTestId("round-selection-summary")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-pending-note")).not.toBeInTheDocument();
  });

  it("keeps the English hint text on the English screen", async () => {
    withRound([8, 9]);
    const user = userEvent.setup();
    renderPanel();
    await user.click(await tick(8));
    expect(screen.getByTestId("round-pending-note")).toHaveTextContent(HINT);
  });
});
