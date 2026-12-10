/**
 * hfu-09 (F08, critique #3): a round asking both halves of a combined vial
 * (in practice a void's {ET, TT} catch-up) offers "ET + TT" as one choice, so
 * one combined vial is reviewed and recorded once for both, linked to ET.
 */

import { fireEvent, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const ET = "Enterotoxaemia (ET)";
const TT = "Tetanus (TT)";
const ET_TT = `${ET} + ${TT}`;

const round = {
  task_id: 42, task_status: "PENDING", initialized: true, snapshot_at: "2026-12-10T05:00:00Z",
  required_components: [ET, TT],
  total_targets: 1, excluded_targets: 0, covered_targets: 0, remaining_units: 2,
  available_additions: 0, limit: 50, offset: 0,
  combined_targets: [{ target: ET_TT, components: [ET, TT], template: ET }],
  targets: [{ animal_id: 8, animal_tag: "GOAT-8", animal_status: "ACTIVE", current_bucket: "FOUNDATION",
    covered_components: [], exclusion_reason: null, excluded_by_id: null,
    excluded_at: null, inclusion_reason: null, added_at: "2026-12-10T05:00:00Z" }],
};

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("the combined ET + TT choice (F08)", () => {
  it("offers the combined vial with its hint and reports its template", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json(round)));
    const change = vi.fn();
    renderWithProviders(
      <HealthRoundProgress taskId={42} component="" onComponentChange={change} onCohortChange={vi.fn()} />,
    );
    const select = await screen.findByRole("combobox", { name: "Component being recorded" });
    expect(screen.getByRole("option", { name: ET_TT })).toBeInTheDocument();
    expect(screen.getByTestId("round-combined-hint")).toHaveTextContent(
      `One vial of ${ET_TT} gives both: choose it to record both at once.`,
    );
    fireEvent.change(select, { target: { value: ET_TT } });
    expect(change).toHaveBeenCalledWith(ET_TT, ET);
    fireEvent.change(select, { target: { value: TT } });
    expect(change).toHaveBeenLastCalledWith(TT, TT);
  });

  it("names the combined vial in Telugu part by part", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json(round)));
    renderWithProviders(
      <LanguageProvider>
        <HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
      </LanguageProvider>,
    );
    expect(
      await screen.findByRole("option", { name: "చిటుకు రోగం (ET) + ధనుర్వాతం (TT)" }),
    ).toBeInTheDocument();
  });

  it("shows no combined choice or hint on a round without it", async () => {
    server.use(
      http.get("/api/health/rounds/42", () =>
        HttpResponse.json({ ...round, required_components: [ET], combined_targets: [] })),
    );
    renderWithProviders(
      <HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />,
    );
    await screen.findByRole("combobox", { name: "Component being recorded" });
    expect(screen.queryByRole("option", { name: ET_TT })).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-combined-hint")).not.toBeInTheDocument();
  });
});
