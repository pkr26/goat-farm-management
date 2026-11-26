import { fireEvent, screen, waitFor } from "@testing-library/react";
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
    expect(change).toHaveBeenCalledWith("Enterotoxaemia (ET)");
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
      ...round, quarantine_animals: 3,
      targets: [{ ...round.targets[0], covered_components: ["Enterotoxaemia (ET)"],
        earlier_dose_components: ["Enterotoxaemia (ET)"] }],
    })));
    renderWithProviders(<HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />);
    expect(await screen.findByTestId("round-target-bucket-8")).toHaveTextContent("Bucket: Foundation");
    expect(screen.getByTestId("round-target-earlier-8")).toHaveTextContent(
      "Covered by an earlier dose: Enterotoxaemia (ET)");
    const note = screen.getByTestId("round-quarantine-note");
    expect(note).toHaveTextContent("3 animals still in purchase-batch quarantine are not in this round");
    // Release is days after the protocol's single FMD/ET/Goat Pox dose, before
    // its booster date: the note must send the booster to that date, never
    // promise that this round gives it (health-02 verification round 2).
    expect(note).toHaveTextContent("needs a booster on the date shown on the animal's vaccination schedule");
    expect(note).toHaveTextContent("Never give it earlier");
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
