/**
 * ui-bug-02-fu (D1) on the feed inventory page's Alert level action,
 * independent checks with the real toaster.
 *
 * An alert level is one setting per feed item: a failed save of maize's
 * level closes once maize's level is saved, and stays when the Manager goes
 * on to save another item's level. A maize level that never saved leaves the
 * low-stock flag and the Buy-feed duty on the old level, so its failure must
 * not be closed by the salt level's confirmation.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import InventoryPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/inventory",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
  // sonner's system-theme detection needs matchMedia, which jsdom lacks.
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
});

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
  reorder_level: 10,
  last_purchase_price_per_kg: null,
  below_reorder_level: false,
};

/** Item ids whose level save cannot reach the server (the signal dropped). */
let unreachable: Set<string>;
let patches: Array<{ id: string; body: { reorder_level: number | null } }>;

beforeEach(() => {
  unreachable = new Set();
  patches = [];
  server.use(
    http.get("/api/feeding/inventory", () => HttpResponse.json([MAIZE, SALT])),
    http.get("/api/feeding/finished-stock", () => HttpResponse.json([])),
    http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    http.patch("/api/feeding/inventory/:itemId", async ({ params, request }) => {
      const id = String(params.itemId);
      if (unreachable.has(id)) return HttpResponse.error();
      const body = (await request.json()) as { reorder_level: number | null };
      patches.push({ id, body });
      const item = id === "3" ? MAIZE : SALT;
      const level = body.reorder_level;
      return HttpResponse.json({
        ...item,
        reorder_level: level,
        below_reorder_level: level !== null && item.qty_on_hand < level,
      });
    }),
  );
});

afterEach(async () => {
  act(() => {
    toast.dismiss();
  });
  await new Promise((resolve) => setTimeout(resolve, 400));
});

function errorToasts(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'));
}

function stockTable(): HTMLElement {
  return document.querySelector('[class~="md:block"] table') as HTMLElement;
}

function rowOf(name: string): HTMLElement {
  return within(stockTable()).getByText(name).closest("tr") as HTMLElement;
}

async function renderInventory() {
  renderWithProviders(
    <>
      <InventoryPage />
      <Toaster />
    </>,
  );
  await waitFor(() => expect(stockTable()).not.toBeNull());
  await screen.findAllByText("Salt");
}

async function saveLevel(user: ReturnType<typeof userEvent.setup>, ingredient: string, kg: string) {
  const trigger = within(rowOf(ingredient)).getByRole("button", { name: `Alert level for ${ingredient}` });
  await waitFor(() => expect(trigger).toBeEnabled());
  await user.click(trigger);
  const dialog = await screen.findByRole("dialog");
  const input = within(dialog).getByLabelText("Alert when stock is below (kg)");
  await user.clear(input);
  await user.type(input, kg);
  await user.click(within(dialog).getByRole("button", { name: "Save level" }));
  return dialog;
}

describe("alert level: only the same item's save settles its failure (ui-bug-02-fu independent)", () => {
  it("keeps maize's failed level when salt's level saves, and closes it once maize's saves", async () => {
    unreachable.add("3");
    const user = userEvent.setup();
    await renderInventory();

    await saveLevel(user, "Crushed maize", "60");
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(patches).toEqual([]);
    // The Manager gives up on maize for now and closes the dialog.
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // Salt's level saves: it says nothing about maize.
    await saveLevel(user, "Salt", "8");
    await waitFor(() => expect(patches).toEqual([{ id: "4", body: { reorder_level: 8 } }]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);

    // The signal is back for maize: its level saves and its failure closes.
    unreachable.delete("3");
    await saveLevel(user, "Crushed maize", "60");
    await waitFor(() => expect(patches).toHaveLength(2));
    expect(patches[1]).toEqual({ id: "3", body: { reorder_level: 60 } });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("closes a failed level once the same item's alerts are turned off instead", async () => {
    unreachable.add("3");
    const user = userEvent.setup();
    await renderInventory();

    const dialog = await saveLevel(user, "Crushed maize", "60");
    await waitFor(() => expect(errorToasts()).toHaveLength(1));

    unreachable.delete("3");
    await user.click(within(dialog).getByRole("button", { name: "No alerts" }));
    await waitFor(() => expect(patches).toEqual([{ id: "3", body: { reorder_level: null } }]));
    expect(await screen.findByText("Crushed maize: alerts turned off.")).toBeInTheDocument();
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });
});
