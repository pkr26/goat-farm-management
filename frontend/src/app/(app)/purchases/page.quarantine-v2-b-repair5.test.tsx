/**
 * quarantine-v2 round B, repair 5 (R1, F8): a purchase's detail leads to the
 * batch's quarantine page (its goats, samples, results and steps), also when
 * no duty is open, for a member who may read Health.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import PurchasesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/purchases",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const BATCH = {
  id: 27, date: "2027-03-01", supplier: "Sharma Goat Farm", count: 3, avg_age_months: 8,
  avg_weight_kg: 18.5, total_price: 27000, notes: null, animals_created: 3, open_tasks: 0,
};

beforeEach(() => {
  server.use(
    http.get("/api/purchases", () => HttpResponse.json({ batches: [BATCH], total: 1, limit: 50, offset: 0 })),
    http.get("/api/purchases/27", () =>
      HttpResponse.json({
        batch: BATCH, animals: [], tasks: [], animals_total: 0, animals_limit: 100, animals_offset: 0,
      }),
    ),
  );
});

describe("repair 5: from a purchase to its quarantine page", () => {
  it.each([
    ["a member who reads Health", ["purchases.view", "health.view"], true],
    ["a buyer", ["purchases.view", "purchases.manage"], false],
  ])("%s", async (_who, permissions, shown) => {
    server.use(permissionsHandler(permissions));
    const user = userEvent.setup();
    renderWithProviders(<PurchasesPage />);
    const row = (await screen.findByText("#27")).closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "View" }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("No open quarantine tasks.");
    const link = within(dialog).queryByTestId("batch-quarantine-link");
    if (!shown) {
      expect(link).not.toBeInTheDocument();
      return;
    }
    expect(link).toHaveAttribute("href", expect.stringMatching(/^\/health\/quarantine\/27\?returnTo=%2Fpurchases/));
  });
});
