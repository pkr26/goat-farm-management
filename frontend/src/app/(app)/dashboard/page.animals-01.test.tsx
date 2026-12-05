/**
 * animals-01 and animals-01-fu: the empty-farm welcome card.
 *
 * - The owner's first step adds the goats already on the farm, opening Add
 *   animal in "Already on the farm – bought earlier" (no quarantine). Only the
 *   owner may add those; anyone else who can add animals records a new
 *   purchase.
 * - Step 2, "Record a purchase batch", needs purchases.manage. The Vet and the
 *   Auditor hold purchases.view only, and the Purchases page hides its create
 *   button from them, so they get no step 2. The Buyer and the owner do.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { ALL_PERMISSIONS, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

// The seeded role presets (backend/app/permissions.py ROLE_PRESETS).
const PRESETS = {
  VET: [
    "animals.view",
    "animals.weight",
    "breeding.manage",
    "breeding.view",
    "buckets.view",
    "dashboard.view",
    "health.manage",
    "health.view",
    "kidding.manage",
    "kidding.view",
    "purchases.view",
    "tasks.complete",
    "tasks.view",
  ],
  AUDITOR: [
    "animals.view",
    "breeding.view",
    "buckets.view",
    "dashboard.view",
    "feeding.view",
    "finance.view",
    "health.view",
    "kidding.view",
    "purchases.view",
    "reports.view",
    "simulation.view",
    "tasks.view",
  ],
  BUYER: [
    "animals.create",
    "animals.view",
    "buckets.view",
    "dashboard.view",
    "health.view",
    "purchases.manage",
    "purchases.view",
    "tasks.complete",
    "tasks.view",
  ],
} as const;

const EMPTY_FARM = {
  buckets: [],
  total_active: 0,
  sex_counts: {},
  status_totals: {},
  todays_tasks: [],
  overdue_tasks: [],
  ultrasounds_due: [],
  kiddings_due: [],
  cull_candidates: [],
  suggestions: [],
  recent_weights: [],
  todays_tasks_total: 0,
  overdue_tasks_total: 0,
  ultrasounds_due_total: 0,
  kiddings_due_total: 0,
  cull_candidates_total: 0,
  suggestions_total: 0,
  recent_weights_total: 0,
  preview_limit: 20,
  recent_weights_limit: 10,
};

async function renderAs(isOwner: boolean, permissions: readonly string[]) {
  server.use(
    http.get("/api/auth/permissions", () =>
      HttpResponse.json({ is_owner: isOwner, permissions }),
    ),
    http.get("/api/dashboard", () => HttpResponse.json(EMPTY_FARM)),
  );
  renderWithProviders(<DashboardPage />);
  await waitFor(() => expect(screen.queryByText(/Loading/)).not.toBeInTheDocument());
  await screen.findByText("Welcome to your new farm");
}

describe("DashboardPage — welcome step 2 (record a purchase batch)", () => {
  it.each([
    ["the Vet", PRESETS.VET],
    ["the Auditor", PRESETS.AUDITOR],
  ])("is hidden from %s, who can only view purchases", async (_who, permissions) => {
    await renderAs(false, permissions);
    expect(screen.queryByText("Record a purchase batch")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open purchases" })).not.toBeInTheDocument();
  });

  it.each([
    ["the Buyer", false, PRESETS.BUYER],
    ["the owner", true, ALL_PERMISSIONS],
  ])("is shown to %s", async (_who, isOwner, permissions) => {
    await renderAs(isOwner, permissions);
    expect(screen.getByText("Record a purchase batch")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open purchases" })).toHaveAttribute(
      "href",
      "/purchases",
    );
  });
});

describe("DashboardPage — welcome step 1 (add animals)", () => {
  it("sends the owner to add the goats already on the farm, without quarantine", async () => {
    await renderAs(true, ALL_PERMISSIONS);
    expect(
      screen.getByText(
        "Add the goats you already own (no quarantine) — tags are how the whole farm connects.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add goats you own" })).toHaveAttribute(
      "href",
      "/animals/new?mode=existing",
    );
  });

  it("sends anyone else who adds animals to a new purchase", async () => {
    await renderAs(false, PRESETS.BUYER);
    expect(
      screen.queryByText(/Add the goats you already own/),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(
        "Add each goat as it is bought: it starts its 45-day quarantine. The owner adds the goats already on the farm.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add animal" })).toHaveAttribute(
      "href",
      "/animals/new",
    );
  });
});
