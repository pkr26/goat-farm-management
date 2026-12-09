/**
 * feeding-fu-03: the Add stock copy no longer leads the owner to add a
 * delivery the crew already received.
 *
 * Since ui-bug-03 the crew receives feed unpriced, and their hint said the
 * owner or accountant "enter the price". The owner's only price field in
 * Feeding is Add stock, which needs a quantity above 0, so an owner pricing a
 * delivery the crew had added added it a second time: stock on hand
 * overstated, and the FEED_REORDER duty (qty_on_hand < reorder_level) closed
 * when it should be open. Now the owner's Add stock says the dialog is for
 * feed arriving now and sends an already-added bill to Finance as a Feed
 * expense; the crew's hint says the bill is recorded under Finance.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import InventoryPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/inventory",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view", "tasks.complete"];

const OWNER_HINT_EN =
  "For feed arriving now. A price books a Feed expense. If the crew already added this " +
  "delivery, do not add it again: record the bill under Finance as a Feed expense.";
const OWNER_HINT_TE =
  "ఇప్పుడు వచ్చిన మేతకే దీన్ని వాడండి. ధర వేస్తే మేత (FEED) ఖర్చు నమోదవుతుంది. ఈ సరుకును " +
  "సిబ్బంది ఇప్పటికే చేర్చి ఉంటే మళ్ళీ చేర్చకండి: బిల్లును ఆర్థికం విభాగంలో మేత ఖర్చుగా నమోదు చేయండి.";
const CREW_HINT_EN = "Give the bill to the owner or accountant. They record it under Finance.";
const CREW_HINT_TE =
  "బిల్లును యజమానికి లేదా అకౌంటెంట్‌కు ఇవ్వండి. వారు దాన్ని ఆర్థికం విభాగంలో నమోదు చేస్తారు.";

const ITEM = {
  id: 3,
  ingredient: "Crushed maize",
  category: "CONCENTRATE",
  unit: "kg",
  qty_on_hand: 45,
  reorder_level: 10,
  below_reorder_level: false,
  last_purchase_price_per_kg: 28.5,
};

let bodies: Array<Record<string, unknown>>;

beforeEach(() => {
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  bodies = [];
  server.use(
    http.get("/api/feeding/inventory", () => HttpResponse.json([ITEM])),
    http.post("/api/feeding/inventory/:itemId/add", async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...ITEM, qty_on_hand: 55 }, { status: 200 });
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

function stockTable() {
  return document.querySelector('[class~="md:block"] table[class*="min-w-[640px]"]') as HTMLElement;
}

async function openAddStock(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <InventoryPage />
    </LanguageProvider>,
  );
  expect((await screen.findAllByText("Crushed maize")).length).toBeGreaterThan(0);
  const row = within(stockTable()).getByText("Crushed maize").closest("tr") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: /^(Add stock|నిల్వ చేర్చు)$/ }));
  return { user, dialog: await screen.findByRole("dialog") };
}

describe("feeding-fu-03: the owner is told not to add a delivery twice", () => {
  it("keeps the catalog copy the spec gives, in both languages", () => {
    expect(en["feedingInventory.addStockHint"]).toBe(OWNER_HINT_EN);
    expect(te["feedingInventory.addStockHint"]).toBe(OWNER_HINT_TE);
    expect(en["feedingInventory.priceHint"]).toBe(CREW_HINT_EN);
    expect(te["feedingInventory.priceHint"]).toBe(CREW_HINT_TE);
    // Finance is the page's own name in the sidebar, in both languages.
    expect(en["feedingInventory.addStockHint"]).toContain(en["nav.finance"]);
    expect(te["feedingInventory.addStockHint"]).toContain(te["nav.finance"]!);
    expect(en["feedingInventory.priceHint"]).toContain(en["nav.finance"]);
    expect(te["feedingInventory.priceHint"]).toContain(te["nav.finance"]!);
  });

  it("tells the owner in Add stock not to add the crew's delivery again", async () => {
    const { user, dialog } = await openAddStock();
    expect(dialog).toHaveTextContent(OWNER_HINT_EN);
    expect(dialog).toHaveTextContent("If the crew already added this delivery, do not add it again");
    expect(within(dialog).queryByTestId("add-stock-price-hint")).toBeNull();
    // The dialog still records a priced delivery arriving now.
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "10");
    await user.type(within(dialog).getByLabelText(/Price per kg/), "24.5");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toEqual([{ qty_kg: 10, price_per_kg: 24.5 }]));
  });

  it("tells the owner the same in Telugu", async () => {
    const { dialog } = await openAddStock("te");
    expect(dialog).toHaveTextContent(OWNER_HINT_TE);
    expect(dialog).toHaveTextContent("మళ్ళీ చేర్చకండి");
    expect(dialog).toHaveTextContent("ఆర్థికం");
  });

  it("tells the crew the bill is recorded under Finance, not that a price is entered", async () => {
    server.use(permissionsHandler(FEEDER));
    const { dialog } = await openAddStock();
    const hint = within(dialog).getByTestId("add-stock-price-hint");
    expect(hint).toHaveTextContent(CREW_HINT_EN);
    expect(hint).toHaveTextContent("Finance");
    expect(hint).not.toHaveTextContent("enter the price");
    expect(dialog).not.toHaveTextContent("do not add it again");
  });

  it("tells the crew the same in Telugu", async () => {
    server.use(permissionsHandler(FEEDER));
    const { dialog } = await openAddStock("te");
    const hint = within(dialog).getByTestId("add-stock-price-hint");
    expect(hint).toHaveTextContent(CREW_HINT_TE);
    expect(hint).toHaveTextContent("ఆర్థికం");
    expect(hint).not.toHaveTextContent("ధరను వారే నమోదు చేస్తారు");
  });
});
