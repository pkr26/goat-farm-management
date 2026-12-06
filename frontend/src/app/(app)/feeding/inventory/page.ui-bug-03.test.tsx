/**
 * ui-bug-03 (UI-063): a priced restock books a FEED expense, so the per-kg
 * price is entered only by someone who records money (the owner, or a
 * finance.manage holder such as the Accountant). The API refuses a price from
 * anyone else with 403; the Add stock dialog offers the feed crew and the Farm
 * Manager (feeding.manage, no finance.manage) quantity only, with a hint who
 * prices the bill.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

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
const MANAGER = ["dashboard.view", "feeding.view", "feeding.manage", "feeding.rations", "finance.view"];
const STORE_KEEPER = ["feeding.view", "feeding.manage", "finance.view", "finance.manage"];

// feeding-fu-03: the bill is recorded under Finance (the old "They enter the
// price" sent the owner to Add stock, adding the crew's delivery twice).
const HINT = "Give the bill to the owner or accountant. They record it under Finance.";
const PRICE_REFUSED = "Only someone who records money can enter a feed price";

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
  // feeding-05: a feeding.rations holder also has the row's Alert level action.
  await user.click(within(row).getByRole("button", { name: /^(Add stock|నిల్వ చేర్చు)$/ }));
  return { user, dialog: await screen.findByRole("dialog") };
}

describe("ui-bug-03: who may price a feed delivery", () => {
  it("gives a Feeder the quantity only, with the hint, and sends no price", async () => {
    server.use(permissionsHandler(FEEDER));
    const { user, dialog } = await openAddStock();

    expect(within(dialog).queryByLabelText(/Price per kg/)).toBeNull();
    expect(within(dialog).queryByRole("spinbutton", { name: /price/i })).toBeNull();
    expect(within(dialog).getByTestId("add-stock-price-hint")).toHaveTextContent(HINT);
    // The automatic-expense note belongs to the people who can price.
    expect(dialog).not.toHaveTextContent("books a Feed expense");

    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "10");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ qty_kg: 10, price_per_kg: null });
  });

  it("gives the Farm Manager without money rights no price field either", async () => {
    server.use(permissionsHandler(MANAGER));
    const { dialog } = await openAddStock();
    expect(within(dialog).queryByLabelText(/Price per kg/)).toBeNull();
    expect(within(dialog).getByTestId("add-stock-price-hint")).toHaveTextContent(HINT);
  });

  it("gives the owner the price field and the expense note", async () => {
    const { user, dialog } = await openAddStock();
    expect(within(dialog).queryByTestId("add-stock-price-hint")).toBeNull();
    // feeding-fu-03: the note also keeps a delivery the crew already added out.
    expect(dialog).toHaveTextContent("For feed arriving now. A price books a Feed expense.");
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "10");
    await user.type(within(dialog).getByLabelText(/Price per kg/), "24.5");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ qty_kg: 10, price_per_kg: 24.5 });
  });

  it("gives a finance.manage holder who receives stock the price field", async () => {
    server.use(permissionsHandler(STORE_KEEPER));
    const { dialog } = await openAddStock();
    expect(within(dialog).getByLabelText(/Price per kg/)).toBeInTheDocument();
    expect(within(dialog).queryByTestId("add-stock-price-hint")).toBeNull();
  });

  it("names the refusal in the worker's words when the server refuses a price", async () => {
    server.use(
      http.post("/api/feeding/inventory/:itemId/add", () =>
        HttpResponse.json({ detail: PRICE_REFUSED, code: "PERMISSION_DENIED" }, { status: 403 }),
      ),
    );
    const { user, dialog } = await openAddStock();
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "10");
    await user.type(within(dialog).getByLabelText(/Price per kg/), "24.5");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Only someone who records money can enter a feed price.",
        scoped("inventory:add"),
      ),
    );
  });

  it("shows the hint in Telugu", async () => {
    server.use(permissionsHandler(FEEDER));
    const { dialog } = await openAddStock("te");
    expect(within(dialog).getByTestId("add-stock-price-hint")).toHaveTextContent(
      "బిల్లును యజమానికి లేదా అకౌంటెంట్‌కు ఇవ్వండి. వారు దాన్ని ఆర్థికం విభాగంలో నమోదు చేస్తారు.",
    );
  });
});
