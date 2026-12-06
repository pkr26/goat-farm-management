/**
 * ui-bug-02-fu (D1) on the feed inventory page, with the real toaster.
 *
 * A failed save's toast closes once the SAME save goes through. Adding stock
 * and mixing feed each record a NEW row on every save, so the save is the
 * entry the dialog holds, not the feed item or the ration. A retry of that
 * entry settles its failure. A different entry, typed after the dialog
 * started over, does not: the failed one left the screen, and its toast is
 * the only sign that the stock on hand is short of it.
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

const ITEM_MAIZE = {
  id: 3,
  ingredient: "Crushed maize",
  category: "ENERGY",
  unit: "kg",
  qty_on_hand: 45,
  reorder_level: 50,
  below_reorder_level: true,
  last_purchase_price_per_kg: 28.5,
};

const RECIPES_PAYLOAD = {
  recipes: [
    { id: 1, code: "LACTATING_60_40", name: "Lactating 60/40", description: null, lines: [] },
    { id: 2, code: "FATTENING_50_50", name: "Fattening 50/50", description: null, lines: [] },
  ],
  allocation: [],
};

/** While true, the signal is down and every save fails before the server. */
let signalDown: boolean;
let addBodies: Record<string, unknown>[];
let mixBodies: Record<string, unknown>[];

beforeEach(() => {
  signalDown = false;
  addBodies = [];
  mixBodies = [];
  server.use(
    http.get("/api/feeding/inventory", () => HttpResponse.json([ITEM_MAIZE])),
    http.get("/api/feeding/recipes", () => HttpResponse.json(RECIPES_PAYLOAD)),
    http.post("/api/feeding/inventory/:itemId/add", async ({ request }) => {
      if (signalDown) return HttpResponse.error();
      const body = (await request.json()) as Record<string, unknown>;
      addBodies.push(body);
      return HttpResponse.json(
        { ...ITEM_MAIZE, qty_on_hand: ITEM_MAIZE.qty_on_hand + Number(body.qty_kg) },
        { status: 200 },
      );
    }),
    http.post("/api/feeding/mix", async ({ request }) => {
      if (signalDown) return HttpResponse.error();
      mixBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ok: true }, { status: 200 });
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

/** The page with the app's one Toaster; `visit` remounts the page alone. */
function page(visit: number) {
  return (
    <>
      <InventoryPage key={visit} />
      <Toaster />
    </>
  );
}

async function renderInventory() {
  const rendered = renderWithProviders(page(1));
  expect((await screen.findAllByText("Crushed maize")).length).toBeGreaterThan(0);
  return rendered;
}

function maizeRow(): HTMLElement {
  // Stock rows also render in the below-md card list: use the desktop table.
  const table = document.querySelector('[class~="md:block"] table[class*="min-w-[640px]"]') as HTMLElement;
  return within(table).getByText("Crushed maize").closest("tr") as HTMLElement;
}

async function openAddStock(user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> {
  const trigger = within(maizeRow()).getByRole("button", { name: "Add stock" });
  await waitFor(() => expect(trigger).toBeEnabled());
  await user.click(trigger);
  return await screen.findByRole("dialog");
}

async function openMix(user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> {
  const trigger = screen.getByRole("button", { name: "Mix batch" });
  await waitFor(() => expect(trigger).toBeEnabled());
  await user.click(trigger);
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByText(/One batch is 100 kg/);
  return dialog;
}

async function mix(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  recipe: string,
  batches: number,
) {
  await user.click(within(dialog).getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: recipe }));
  const field = within(dialog).getByLabelText(/Batches/);
  await user.clear(field);
  await user.type(field, String(batches));
  await user.click(within(dialog).getByRole("button", { name: "Mix batch" }));
}

describe("add stock: only the same delivery settles its failure (ui-bug-02-fu D1)", () => {
  it("closes the failure when the delivery the dialog still holds is saved", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderInventory();

    let dialog = await openAddStock(user);
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "100");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;

    // Closed and opened again: the form still holds the 100 kg delivery.
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    dialog = await openAddStock(user);
    expect(within(dialog).getByLabelText(/Quantity \(kg\)/)).toHaveValue(100);
    await user.click(within(dialog).getByRole("button", { name: "Add" }));

    await waitFor(() => expect(addBodies).toHaveLength(1));
    expect(addBodies[0]).toMatchObject({ qty_kg: 100 });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("keeps a failed delivery's error when another delivery is added after the page was opened again", async () => {
    signalDown = true;
    const user = userEvent.setup();
    const { rerender } = await renderInventory();

    // 100 kg of maize never reaches the server.
    const dialog = await openAddStock(user);
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "100");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // The storekeeper goes to another page and comes back (the one Toaster
    // stays), then adds a 50 kg delivery into the blank form.
    rerender(page(2));
    expect((await screen.findAllByText("Crushed maize")).length).toBeGreaterThan(0);
    const fresh = await openAddStock(user);
    expect(within(fresh).getByLabelText(/Quantity \(kg\)/)).toHaveValue(null);
    await user.type(within(fresh).getByLabelText(/Quantity \(kg\)/), "50");
    await user.click(within(fresh).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(addBodies).toHaveLength(1));
    expect(addBodies[0]).toMatchObject({ qty_kg: 50 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // The 100 kg delivery was never recorded: its failure must still show.
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(errorToasts()).toHaveLength(1);
  });
});

describe("mix feed: only the same mix settles its failure (ui-bug-02-fu D1)", () => {
  it("closes the failure when the retry in the same dialog makes the mix", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderInventory();

    const dialog = await openMix(user);
    await mix(user, dialog, "Lactating 60/40 (LACTATING_60_40)", 5);
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;

    await user.click(within(dialog).getByRole("button", { name: "Mix batch" }));
    await waitFor(() => expect(mixBodies).toHaveLength(1));
    expect(mixBodies[0]).toMatchObject({ recipe_code: "LACTATING_60_40", batch_kg: 500 });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("keeps a failed mix's error when a mix of the same ration is made from a fresh dialog", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderInventory();

    // 500 kg of the lactation ration is never recorded; the dialog is closed
    // (it resets on open) and a 100 kg mix of the same ration is made.
    const dialog = await openMix(user);
    await mix(user, dialog, "Lactating 60/40 (LACTATING_60_40)", 5);
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    const fresh = await openMix(user);
    expect(within(fresh).getByLabelText(/Batches/)).toHaveValue(1);
    await mix(user, fresh, "Lactating 60/40 (LACTATING_60_40)", 1);
    await waitFor(() => expect(mixBodies).toHaveLength(1));
    expect(mixBodies[0]).toMatchObject({ recipe_code: "LACTATING_60_40", batch_kg: 100 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(errorToasts()).toHaveLength(1);
  });

  it("keeps a failed mix's error when the same dialog then makes another ration's mix", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderInventory();

    const dialog = await openMix(user);
    await mix(user, dialog, "Lactating 60/40 (LACTATING_60_40)", 5);
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;

    await mix(user, dialog, "Fattening 50/50 (FATTENING_50_50)", 2);
    await waitFor(() => expect(mixBodies).toHaveLength(1));
    expect(mixBodies[0]).toMatchObject({ recipe_code: "FATTENING_50_50", batch_kg: 200 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(errorToasts()).toHaveLength(1);
  });
});
