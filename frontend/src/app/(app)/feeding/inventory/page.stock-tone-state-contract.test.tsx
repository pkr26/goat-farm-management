import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import InventoryPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/inventory", useSearchParams: () => new URLSearchParams(), useParams: () => ({}),
}));

// feeding-05: the low flag is the server's below_reorder_level (stock strictly
// below a set level), the same rule as the Farm Manager's "Buy feed" duty and
// the SMS. The page no longer compares the numbers itself (it used <=, so
// stock exactly at its level read "low" here but raised no alert).
it("uses the server's low-stock flag for warning tone on both stock surfaces", async () => {
  const items = [
    { ingredient: "Below threshold", qty_on_hand: 4, reorder_level: 5, low: true },
    { ingredient: "Threshold reached", qty_on_hand: 5, reorder_level: 5, low: false },
    { ingredient: "Stock above threshold", qty_on_hand: 6, reorder_level: 5, low: false },
    { ingredient: "Threshold absent", qty_on_hand: 0, reorder_level: null, low: false },
    // The flag wins over the page's own arithmetic.
    { ingredient: "Server says low", qty_on_hand: 9, reorder_level: 5, low: true },
  ];
  server.use(http.get("/api/feeding/inventory", () => HttpResponse.json(items.map((item, index) => ({
    id: index + 1, ingredient: item.ingredient, category: "CONCENTRATE", unit: "kg",
    qty_on_hand: item.qty_on_hand, reorder_level: item.reorder_level, last_purchase_price_per_kg: 0,
    below_reorder_level: item.low,
  })))));
  renderWithProviders(<InventoryPage />);
  const table = await screen.findByRole("table");
  for (const item of items) {
    const row = within(table).getByRole("row", { name: new RegExp(item.ingredient) });
    const name = screen.getAllByText(item.ingredient).find((element) => element.tagName === "SPAN")!;
    const mobileCard = name.parentElement!.parentElement!;
    for (const surface of [row, mobileCard]) {
      expect(surface).toHaveAttribute("data-low", String(item.low));
      if (item.low) expect(within(surface).getByText("low")).toBeInTheDocument();
      else expect(within(surface).queryByText("low")).not.toBeInTheDocument();
    }
  }
});
