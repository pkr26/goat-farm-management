/**
 * ui-bug-09: the owner console's screening-flags column belongs to Photo
 * screening. On a server with it off the column (and its weight in the
 * worst-first ranking) goes with the feature.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { capabilitiesHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import OwnerPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/owner",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    selectFarm: vi.fn(),
    farmId: 1,
    farms: [
      { id: 1, name: "Flagged Farm", timezone: "Asia/Kolkata", role: null },
      { id: 2, name: "Busy Farm", timezone: "Asia/Kolkata", role: null },
    ],
  }),
}));

function farm(id: number, name: string, pending: number, flags: number) {
  return {
    farm_id: id,
    farm_name: name,
    timezone: "Asia/Kolkata",
    active_animals: 20,
    overdue_duties: 0,
    todays_duties_pending: pending,
    todays_duties_done: 0,
    kidding_watch: 0,
    movement_restricted: 0,
    open_screening_flags: flags,
    month_income: "0.00",
    month_expense: "0.00",
    month_net: "0.00",
  };
}

beforeEach(() => {
  server.use(
    http.get("/api/owner/overview", () =>
      HttpResponse.json({ farms: [farm(2, "Busy Farm", 5, 0), farm(1, "Flagged Farm", 0, 3)] }),
    ),
    http.get("/api/owner/benchmarks", () => HttpResponse.json({ days: 90, farms: [] })),
  );
});

function overviewTable(): HTMLElement {
  const table = screen.getByText("Busy Farm").closest("table");
  expect(table).not.toBeNull();
  return table as HTMLElement;
}

function farmOrder(): string[] {
  return within(overviewTable())
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("cell")[0]!.textContent ?? "");
}

describe("owner console on a server without Photo screening (ui-bug-09)", () => {
  it("drops the screening-flags column and its weight in the ranking", async () => {
    server.use(capabilitiesHandler({ screening: false }));
    renderWithProviders(<OwnerPage />, createTestQueryClient());

    await screen.findByText("Busy Farm");
    await waitFor(() =>
      expect(within(overviewTable()).queryByRole("columnheader", { name: "Screening flags" })).toBeNull(),
    );
    // Five pending duties outrank three flags nobody can review here.
    expect(farmOrder()).toEqual(["Busy Farm", "Flagged Farm"]);
    for (const row of within(overviewTable()).getAllByRole("row")) {
      expect(within(row).queryAllByRole("cell").length + within(row).queryAllByRole("columnheader").length).toBe(8);
    }
  });

  it("keeps the column and ranks open flags first on a server that screens photos", async () => {
    server.use(capabilitiesHandler({ screening: true }));
    renderWithProviders(<OwnerPage />, createTestQueryClient());

    await screen.findByText("Busy Farm");
    expect(
      await within(overviewTable()).findByRole("columnheader", { name: "Screening flags" }),
    ).toBeInTheDocument();
    await waitFor(() => expect(farmOrder()).toEqual(["Flagged Farm", "Busy Farm"]));
  });
});
