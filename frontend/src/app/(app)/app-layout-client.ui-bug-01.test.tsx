/**
 * ui-bug-01 (F9): a worker on the Farm Manager preset (no simulation.view,
 * no finance.view, no team.manage) sees every daily-operations module in the
 * sidebar and none of Finance, Planner, Simulation, Ops Simulation or Team.
 * Once the owner gives Plan and Money back, the four business links return.
 * No nav code changed: the links follow the permissions.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { FARM_MANAGER_PRESET, PLAN_AND_MONEY } from "@/test/fixtures/farm-manager-preset";
import { permissionsHandler, server, TEST_FARMS } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { AppLayoutClient as AppLayout } from "./app-layout-client";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});

const DAILY = [
  "Dashboard",
  "Animals",
  "Buckets",
  "Breeding",
  "Kidding",
  "Health",
  "Feeding",
  "Purchases",
  "Tasks",
  "Reports",
];
const PLAN_AND_MONEY_LINKS = ["Finance", "Planner", "Simulation", "Ops Simulation"];

function navLabels(): string[] {
  return screen
    .getAllByRole("link")
    .filter((el) => el.closest('[data-slot="sidebar-content"]'))
    .map((el) => el.textContent ?? "");
}

function asManager(permissions: readonly string[]) {
  server.use(
    permissionsHandler([...permissions]),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ ...TEST_FARMS[0], role: "Farm Manager" }]),
    ),
  );
}

describe("AppLayout — the Farm Manager preset (ui-bug-01)", () => {
  it("shows the daily-operations modules and hides Plan, Money and Team", async () => {
    asManager(FARM_MANAGER_PRESET);
    renderWithProviders(<AppLayout defaultOpen={true}>{null}</AppLayout>);
    await waitFor(() => expect(navLabels()).toContain("Purchases"));
    const labels = navLabels();
    for (const label of DAILY) expect(labels, label).toContain(label);
    for (const label of [...PLAN_AND_MONEY_LINKS, "Team"]) {
      expect(labels, label).not.toContain(label);
    }
  });

  it("gives the four business links back with Plan and Money, still without Team", async () => {
    asManager([...FARM_MANAGER_PRESET, ...PLAN_AND_MONEY]);
    renderWithProviders(<AppLayout defaultOpen={true}>{null}</AppLayout>);
    await waitFor(() => expect(navLabels()).toContain("Finance"));
    const labels = navLabels();
    for (const label of PLAN_AND_MONEY_LINKS) expect(labels, label).toContain(label);
    expect(labels).not.toContain("Team");
  });
});
