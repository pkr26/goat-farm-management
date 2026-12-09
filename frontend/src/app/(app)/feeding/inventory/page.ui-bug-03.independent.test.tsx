/**
 * ui-bug-03 (UI-063), independent tester: only whoever records money (the
 * owner, or a finance.manage holder) sees the per-kg price on Add stock.
 *
 * Aims at what the implementer's file does not pin: the phone card's Add
 * stock button (the crew's tablet layout), a money recorder who leaves the
 * price blank, the Accountant who prices but does not receive (no Add stock
 * at all), the server refusal read in Telugu, and the Telugu hint for the
 * Farm Manager.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";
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
/** Seeded Accountant plus the feeding view: prices, never receives. */
const ACCOUNTANT = ["dashboard.view", "animals.view", "feeding.view", "finance.view", "finance.manage"];
const STORE_KEEPER = ["feeding.view", "feeding.manage", "finance.view", "finance.manage"];

// feeding-fu-03: the bill is recorded under Finance (ఆర్థికం).
const HINT_EN = "Give the bill to the owner or accountant. They record it under Finance.";
const HINT_TE = "బిల్లును యజమానికి లేదా అకౌంటెంట్‌కు ఇవ్వండి. వారు దాన్ని ఆర్థికం విభాగంలో నమోదు చేస్తారు.";
const PRICE_REFUSED = "Only someone who records money can enter a feed price";

const ITEM = {
  id: 7,
  ingredient: "Soya DOC",
  category: "CONCENTRATE",
  unit: "kg",
  qty_on_hand: 120,
  reorder_level: 50,
  below_reorder_level: false,
  last_purchase_price_per_kg: 42,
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
      return HttpResponse.json({ ...ITEM, qty_on_hand: 145 }, { status: 200 });
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

async function renderStock(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <InventoryPage />
    </LanguageProvider>,
  );
  expect((await screen.findAllByText("Soya DOC")).length).toBeGreaterThan(0);
}

/** The below-md stock card (the crew's tablet/phone layout). */
function phoneCard(): HTMLElement {
  const card = screen
    .getAllByText("Soya DOC")
    .map((el) => el.closest("[data-low]") as HTMLElement | null)
    .find((el) => el !== null);
  expect(card).toBeTruthy();
  return card as HTMLElement;
}

function tableRow(): HTMLElement {
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  return within(table).getByText("Soya DOC").closest("tr") as HTMLElement;
}

describe("ui-bug-03 independent: who may price a feed delivery", () => {
  it("gives the Feeder on the phone card the quantity only, and sends no price", async () => {
    server.use(permissionsHandler(FEEDER));
    const user = userEvent.setup();
    await renderStock();

    await user.click(within(phoneCard()).getByRole("button", { name: "Add stock" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByLabelText(/Price per kg/)).toBeNull();
    expect(within(dialog).getAllByRole("spinbutton")).toHaveLength(1);
    expect(within(dialog).getByTestId("add-stock-price-hint")).toHaveTextContent(HINT_EN);
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "25");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toEqual([{ qty_kg: 25, price_per_kg: null }]));
  });

  it("lets a money recorder who leaves the price blank receive unpriced", async () => {
    server.use(permissionsHandler(STORE_KEEPER));
    const user = userEvent.setup();
    await renderStock();

    await user.click(within(tableRow()).getByRole("button", { name: "Add stock" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText(/Price per kg/)).toBeInTheDocument();
    // feeding-fu-03: the note also keeps a delivery the crew already added out.
    expect(dialog).toHaveTextContent("For feed arriving now. A price books a Feed expense.");
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "25");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toEqual([{ qty_kg: 25, price_per_kg: null }]));
  });

  it("sends the money recorder's typed price from the phone card", async () => {
    server.use(permissionsHandler(STORE_KEEPER));
    const user = userEvent.setup();
    await renderStock();

    await user.click(within(phoneCard()).getByRole("button", { name: "Add stock" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "25");
    await user.type(within(dialog).getByLabelText(/Price per kg/), "41.5");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toEqual([{ qty_kg: 25, price_per_kg: 41.5 }]));
  });

  it("gives the Accountant, who prices but does not receive, no Add stock at all", async () => {
    server.use(permissionsHandler(ACCOUNTANT));
    await renderStock();
    expect(screen.queryAllByRole("button", { name: "Add stock" })).toHaveLength(0);
  });

  it("shows the Farm Manager the Telugu hint instead of the price", async () => {
    server.use(permissionsHandler(MANAGER));
    const user = userEvent.setup();
    await renderStock("te");

    const triggers = within(tableRow()).getAllByRole("button");
    await user.click(triggers[0]);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("add-stock-price-hint")).toHaveTextContent(HINT_TE);
    expect(within(dialog).queryByLabelText(/కిలోకు ధర/)).toBeNull();
    expect(within(dialog).getAllByRole("spinbutton")).toHaveLength(1);
  });

  it("reads the server's price refusal to a Telugu user in Telugu", async () => {
    // e.g. the owner took finance.manage away while the dialog was open.
    server.use(
      permissionsHandler(STORE_KEEPER),
      http.post("/api/feeding/inventory/:itemId/add", () =>
        HttpResponse.json({ detail: PRICE_REFUSED, code: "PERMISSION_DENIED" }, { status: 403 }),
      ),
    );
    const user = userEvent.setup();
    await renderStock("te");

    await user.click(within(tableRow()).getAllByRole("button")[0]);
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/పరిమాణం/), "25");
    await user.type(within(dialog).getByLabelText(/కిలోకు ధర/), "41.5");
    await user.click(within(dialog).getByRole("button", { name: "చేర్చు" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "మేత ధరను డబ్బు లెక్కలు నమోదు చేసేవారు మాత్రమే నమోదు చేయగలరు.",
        scoped("inventory:add"),
      ),
    );
    expect(toast.success).not.toHaveBeenCalled();
  });
});
