/**
 * feeding-fu-04 (item 7): the low-stock banner and the low phone cards drew
 * their border with `border-warning-tint-border`, a token globals.css never
 * defined (it has warning, warning-tint and warning-tint-foreground), so
 * Tailwind generated nothing and they fell back to the plain border colour.
 * They now use `border-warning/40`, the feeding plan's warning border, which
 * globals.css defines for light and dark.
 *
 * These assert utility classes because the defect IS a class name; the state
 * itself is asserted through data-low / data-tone.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import InventoryPage from "./page";

const nav = vi.hoisted(() => ({ params: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/inventory",
  useSearchParams: () => nav.params,
  useParams: () => ({}),
}));

const MAIZE = {
  id: 3,
  ingredient: "Crushed maize",
  category: "CONCENTRATE",
  unit: "kg",
  qty_on_hand: 20,
  reorder_level: 50,
  last_purchase_price_per_kg: 28.5,
  below_reorder_level: true,
};
const SALT = {
  id: 4,
  ingredient: "Salt",
  category: "CONCENTRATE",
  unit: "kg",
  qty_on_hand: 10,
  reorder_level: 5,
  last_purchase_price_per_kg: null,
  below_reorder_level: false,
};

function serve(items: unknown[]) {
  server.use(
    http.get("/api/feeding/inventory", () => HttpResponse.json(items)),
    http.get("/api/feeding/finished-stock", () => HttpResponse.json([])),
  );
}

function phoneCards(): HTMLElement {
  return document.querySelector(".md\\:hidden") as HTMLElement;
}

function cardOf(name: string): HTMLElement {
  return within(phoneCards()).getByText(name).closest("[data-low]") as HTMLElement;
}

beforeEach(() => {
  nav.params = new URLSearchParams();
});

describe("the low-stock warning border is a defined token", () => {
  it("the ?low=1 banner uses border-warning/40", async () => {
    nav.params = new URLSearchParams("low=1");
    serve([MAIZE, SALT]);
    renderWithProviders(<InventoryPage />);
    const banner = await screen.findByTestId("low-stock-filter");
    expect(banner).toHaveAttribute("data-tone", "warning");
    expect(banner.classList).toContain("border-warning/40");
    expect(banner.className).not.toContain("border-warning-tint-border");
  });

  it("a low phone card uses border-warning/40 when low, the plain border otherwise", async () => {
    serve([MAIZE, SALT]);
    renderWithProviders(<InventoryPage />);
    await waitFor(() => expect(phoneCards()).not.toBeNull());
    await within(phoneCards()).findByText("Crushed maize");
    const low = cardOf("Crushed maize");
    expect(low).toHaveAttribute("data-low", "true");
    expect(low.classList).toContain("data-[low=true]:border-warning/40");
    expect(low.className).not.toContain("border-warning-tint-border");
    const enough = cardOf("Salt");
    expect(enough).toHaveAttribute("data-low", "false");
    // The same classes: the data-low variant decides, so a card that is not
    // low keeps the plain border.
    expect(enough.className).toBe(low.className);
  });
});
