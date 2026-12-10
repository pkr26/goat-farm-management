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

const round = {
  task_id: 42, task_status: "PENDING", initialized: true, snapshot_at: "2026-10-03T12:00:00Z",
  required_components: ["Enterotoxaemia (ET)", "Haemorrhagic Septicaemia (HS)"],
  total_targets: 2, excluded_targets: 0, covered_targets: 0, remaining_units: 3,
  available_additions: 0, limit: 50, offset: 0,
  targets: [{ animal_id: 8, animal_tag: "GOAT-8", animal_status: "ACTIVE", current_bucket: "FOUNDATION",
    covered_components: ["Haemorrhagic Septicaemia (HS)"], exclusion_reason: null, excluded_by_id: null,
    excluded_at: null, inclusion_reason: null, added_at: "2026-10-03T12:00:00Z" }],
};

describe("HealthRoundProgress", () => {
  it("requires explicit start and displays the declared component coverage", async () => {
    let started = false;
    server.use(
      // available_additions: what a start would declare; 0 now disables Start (health-02).
      http.get("/api/health/rounds/42", () => HttpResponse.json({ ...round, initialized: started, available_additions: 2 })),
      http.post("/api/health/rounds/42/start", () => { started = true; return HttpResponse.json(round); }),
    );
    const change = vi.fn();
    renderWithProviders(<HealthRoundProgress taskId={42} component="" onComponentChange={change} onCohortChange={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start herd round" }));
    const component = await screen.findByRole("combobox", { name: "Component being recorded" });
    fireEvent.change(component, { target: { value: "Enterotoxaemia (ET)" } });
    expect(change).toHaveBeenCalledWith("Enterotoxaemia (ET)", "Enterotoxaemia (ET)");
    expect(screen.getByText(/3 component doses remaining/)).toBeInTheDocument();
    expect(screen.getByText(/Recorded components: Haemorrhagic/)).toBeInTheDocument();
  });

  it("requires a reason and submits only the selected targets for exclusion", async () => {
    let body: unknown;
    server.use(
      http.get("/api/health/rounds/42", () => HttpResponse.json(round)),
      http.post("/api/health/rounds/42/exclusions", async ({ request }) => {
        body = await request.json(); return HttpResponse.json(round);
      }),
    );
    const changed = vi.fn();
    renderWithProviders(<HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={changed} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select GOAT-8 for exclusion" }));
    const exclude = screen.getByRole("button", { name: "Exclude selected targets" });
    expect(exclude).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: "Reason for cohort change" }), { target: { value: "Vet deferred dose" } });
    fireEvent.click(exclude);
    await waitFor(() => expect(body).toEqual({ animal_ids: [8], reason: "Vet deferred dose" }));
    await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  });

  it("shows each target's bucket, the earlier-dose credit and the batch quarantine note", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json({
      ...round, quarantine_animals: 3, quarantine_joins_on_release: true,
      targets: [{ ...round.targets[0], covered_components: ["Enterotoxaemia (ET)"],
        earlier_dose_components: ["Enterotoxaemia (ET)"] }],
    })));
    renderWithProviders(<HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />);
    expect(await screen.findByTestId("round-target-bucket-8")).toHaveTextContent("Bucket: Foundation");
    expect(screen.getByTestId("round-target-earlier-8")).toHaveTextContent(
      "Covered by an earlier dose: Enterotoxaemia (ET)");
    const note = screen.getByTestId("round-quarantine-note");
    // hfu-02 re-baseline: the release lists the batch in this open round and
    // credits its quarantine doses; the booster detail moved to the docs.
    // hfu-13 re-baseline: only those old enough join, and only while the
    // round is still open at release (a closed one is caught up instead).
    expect(note).toHaveTextContent("3 animals in purchase-batch quarantine are not on this list");
    expect(note).toHaveTextContent(
      "If this round is still open when the batch is released, those old enough join it automatically");
    expect(note).toHaveTextContent("Do not add them before release");
    // Never promise that this round gives the booster (health-02 round 2).
    expect(note.textContent).not.toMatch(/round gives[^.]*booster/i);
  });

  it("omits the quarantine note and earlier-dose line when they do not apply", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json(round)));
    renderWithProviders(<HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />);
    expect(await screen.findByTestId("round-target-bucket-8")).toBeInTheDocument();
    expect(screen.queryByTestId("round-target-earlier-8")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-quarantine-note")).not.toBeInTheDocument();
  });

  it("does not offer Start when no animal outside batch quarantine can join", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json({
      ...round, initialized: false, snapshot_at: null, total_targets: 0, remaining_units: 0,
      targets: [], available_additions: 0, quarantine_animals: 3,
    })));
    renderWithProviders(<HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Start herd round" })).toBeDisabled();
    expect(screen.getByTestId("round-nothing-to-start")).toHaveTextContent(
      "No animal can join this round yet: animals in purchase-batch quarantine follow their batch's schedule");
    expect(screen.getByTestId("round-quarantine-note")).toBeInTheDocument();
  });
});

/**
 * health-04 (fe-health-screening-1): the reason field is shared by "Add a
 * new arrival" and "Exclude selected targets". Enter there must run the one
 * action the operator has set up, never submit an enclosing record form, and
 * every pending cohort edit must be reported so the record button can wait.
 */
describe("HealthRoundProgress Enter key and pending edits (health-04)", () => {
  const twoTargets = {
    ...round,
    total_targets: 2,
    targets: [
      round.targets[0],
      { ...round.targets[0], animal_id: 9, animal_tag: "GOAT-9", covered_components: [] },
    ],
  };

  function withRequests() {
    const exclusions: unknown[] = [];
    const additions: unknown[] = [];
    server.use(
      http.get("/api/health/rounds/42", () => HttpResponse.json(twoTargets)),
      http.post("/api/health/rounds/42/exclusions", async ({ request }) => {
        exclusions.push(await request.json()); return HttpResponse.json(twoTargets);
      }),
      http.post("/api/health/rounds/42/targets", async ({ request }) => {
        additions.push(await request.json()); return HttpResponse.json(twoTargets);
      }),
      http.get("/api/health/animals", () => HttpResponse.json({
        animals: [{ id: 31, tag_number: "NEW-31", name: null, current_bucket: "FOUNDATION" }],
        total: 1, limit: 50, offset: 0,
      })),
    );
    return { exclusions, additions };
  }

  function renderInForm(props: { onPendingChange?: (pending: boolean) => void; disabled?: boolean } = {}) {
    const submitted = vi.fn((event: React.FormEvent) => event.preventDefault());
    const cohortChanged = vi.fn();
    const view = renderWithProviders(
      <form onSubmit={submitted}>
        <HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()}
          onCohortChange={cohortChanged} {...props} />
        <button type="submit">Record the dose</button>
      </form>,
    );
    return { submitted, cohortChanged, ...view };
  }

  // Behavioural tests find controls by role and name, so on the old code
  // they fail for the behaviour itself; one test pins the test ids.
  const tick = (tag: string) => screen.findByRole("checkbox", { name: `Select ${tag} for exclusion` });
  const reasonBox = () => screen.getByRole("textbox", { name: "Reason for cohort change" });
  const addButton = () => screen.getByRole("button", { name: "Add an animal to this round" });
  const excludeButton = () => screen.getByRole("button", { name: "Exclude selected targets" });

  async function pickArrival(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: /NEW-31/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }

  it("exposes stable test hooks for the target boxes, reason and both actions", async () => {
    withRequests();
    renderInForm();
    expect(await screen.findByTestId("round-target-8")).toBe(
      screen.getByRole("checkbox", { name: "Select GOAT-8 for exclusion" }));
    expect(screen.getByTestId("round-target-9")).toBe(
      screen.getByRole("checkbox", { name: "Select GOAT-9 for exclusion" }));
    expect(screen.getByTestId("round-reason")).toBe(
      screen.getByRole("textbox", { name: "Reason for cohort change" }));
    expect(screen.getByTestId("round-add")).toBe(screen.getByRole("button", { name: "Add an animal to this round" }));
    expect(screen.getByTestId("round-exclude")).toBe(
      screen.getByRole("button", { name: "Exclude selected targets" }));
  });

  it("runs only the exclusion on Enter when targets are ticked, and never submits the enclosing form", async () => {
    const { exclusions, additions } = withRequests();
    const user = userEvent.setup();
    const { submitted, cohortChanged } = renderInForm();
    await user.click(await tick("GOAT-8"));
    await user.type(reasonBox(), "Sick - vet deferred{Enter}");

    await waitFor(() => expect(exclusions).toEqual([{ animal_ids: [8], reason: "Sick - vet deferred" }]));
    expect(additions).toEqual([]);
    expect(submitted).not.toHaveBeenCalled();
    await waitFor(() => expect(reasonBox()).toHaveValue(""));
    expect(cohortChanged).toHaveBeenCalledOnce();
  });

  it("runs only the addition on Enter when an arrival is chosen and nothing is ticked", async () => {
    const { exclusions, additions } = withRequests();
    const user = userEvent.setup();
    const { submitted } = renderInForm();
    await tick("GOAT-8");
    await pickArrival(user);
    await user.type(reasonBox(), "Bought from Bodhan market{Enter}");

    await waitFor(() => expect(additions).toEqual([{ animal_ids: [31], reason: "Bought from Bodhan market" }]));
    expect(exclusions).toEqual([]);
    expect(submitted).not.toHaveBeenCalled();
  });

  it("does nothing on Enter when both actions, or neither, are ready", async () => {
    const { exclusions, additions } = withRequests();
    const user = userEvent.setup();
    const { submitted } = renderInForm();
    await tick("GOAT-8");
    // Neither: a reason with nothing ticked and no arrival.
    await user.type(reasonBox(), "Checking{Enter}");
    // Both: a ticked target AND a chosen arrival share the one reason.
    await user.click(await tick("GOAT-9"));
    await pickArrival(user);
    await user.type(reasonBox(), "{Enter}");
    // Neither again: no reason at all.
    await user.clear(reasonBox());
    await user.type(reasonBox(), "{Enter}");

    // Let any request the keystrokes could have started land.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(exclusions).toEqual([]);
    expect(additions).toEqual([]);
    expect(submitted).not.toHaveBeenCalled();
    expect(addButton()).toBeDisabled();
    expect(excludeButton()).toBeDisabled();
  });

  it("ignores the Enter that commits an input-method composition", async () => {
    const { exclusions } = withRequests();
    renderInForm();
    fireEvent.click(await tick("GOAT-8"));
    const reason = reasonBox();
    fireEvent.change(reason, { target: { value: "జ్వరం" } });
    fireEvent.keyDown(reason, { key: "Enter", isComposing: true });
    fireEvent.keyDown(reason, { key: "Enter", keyCode: 229 });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(exclusions).toEqual([]);
  });

  it("reports every pending edit and clears it once the change is saved", async () => {
    withRequests();
    const pending = vi.fn();
    const user = userEvent.setup();
    renderInForm({ onPendingChange: pending });
    await user.click(await tick("GOAT-8"));
    expect(pending).toHaveBeenLastCalledWith(true);
    await user.click(await tick("GOAT-8"));
    expect(pending).toHaveBeenLastCalledWith(false);
    // Whitespace is not a reason and cannot change the cohort.
    await user.type(reasonBox(), "  ");
    expect(pending).toHaveBeenLastCalledWith(false);
    await user.type(reasonBox(), "Lame");
    expect(pending).toHaveBeenLastCalledWith(true);
    await user.clear(reasonBox());
    expect(pending).toHaveBeenLastCalledWith(false);
    await pickArrival(user);
    expect(pending).toHaveBeenLastCalledWith(true);
    const editsSoFar = pending.mock.calls.length;
    await user.click(await tick("GOAT-9"));
    // Every edit is reported, not only a change of the pending flag, so the
    // page can drop a reviewed snapshot on each one.
    expect(pending.mock.calls.length).toBeGreaterThan(editsSoFar);
    await user.click(await tick("GOAT-9"));
    await user.type(reasonBox(), "Bought at Bodhan");
    await user.click(addButton());
    await waitFor(() => expect(pending).toHaveBeenLastCalledWith(false));
    expect(reasonBox()).toHaveValue("");
  });

  it("lets the operator withdraw a chosen arrival, so a pending edit can always be cleared", async () => {
    const { additions } = withRequests();
    const pending = vi.fn();
    const user = userEvent.setup();
    renderInForm({ onPendingChange: pending });
    await tick("GOAT-8");
    await pickArrival(user);
    expect(pending).toHaveBeenLastCalledWith(true);
    expect(screen.getByRole("button", { name: "Animal to add" })).toHaveTextContent("NEW-31");

    await user.click(screen.getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name: "— none —" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(pending).toHaveBeenLastCalledWith(false);
    expect(screen.getByRole("button", { name: "Animal to add" })).toHaveTextContent("Pick an animal");
    await user.type(reasonBox(), "Bought at Bodhan{Enter}");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(additions).toEqual([]);
    expect(addButton()).toBeDisabled();
  });

  it("reports a pending edit as gone when the panel unmounts", async () => {
    withRequests();
    const pending = vi.fn();
    const { unmount } = renderInForm({ onPendingChange: pending });
    fireEvent.click(await tick("GOAT-8"));
    expect(pending).toHaveBeenLastCalledWith(true);
    unmount();
    expect(pending).toHaveBeenLastCalledWith(false);
  });

  it("locks every cohort control and the Enter action while disabled", async () => {
    const { exclusions } = withRequests();
    const { rerender } = renderInForm();
    fireEvent.click(await tick("GOAT-8"));
    fireEvent.change(reasonBox(), { target: { value: "Sick" } });
    rerender(
      <form onSubmit={(event) => event.preventDefault()}>
        <HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()}
          onCohortChange={vi.fn()} disabled />
      </form>,
    );
    expect(await tick("GOAT-9")).toBeDisabled();
    expect(reasonBox()).toBeDisabled();
    expect(excludeButton()).toBeDisabled();
    expect(addButton()).toBeDisabled();
    expect(screen.getByRole("combobox", { name: "Component being recorded" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Animal to add" })).toBeDisabled();
    fireEvent.keyDown(reasonBox(), { key: "Enter" });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(exclusions).toEqual([]);
  });
});
