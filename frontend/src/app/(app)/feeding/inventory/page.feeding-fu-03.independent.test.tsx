/**
 * feeding-fu-03, independent verification (written by the tester, not the
 * implementer): the Add stock copy that kept the owner adding the crew's
 * delivery twice.
 *
 * Aimed at what page.feeding-fu-03.test.tsx does not pin:
 * - who reads which hint, by the real presets: a store keeper who records
 *   money (finance.manage, not the owner) gets the owner's warning and the
 *   price field; the Farm Manager (finance.view only) gets the crew's hint;
 * - the phone card's Add stock says the same as the table's;
 * - the words the hints send the owner to are the Finance page's own: the
 *   sidebar's Finance (ఆర్థికం) and the Feed (మేత) expense category;
 * - the owner's Add stock still records a delivery arriving now, unpriced or
 *   priced, exactly as before.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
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

/** The seeded presets (backend app/permissions.py), feeding-relevant part. */
const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations", "finance.view", "simulation.view"];
const STORE_KEEPER = ["feeding.view", "feeding.manage", "finance.view", "finance.manage"];

const OWNER_SENTENCE_EN = "If the crew already added this delivery, do not add it again";
const OWNER_HINT_EN =
  "For feed arriving now. A price books a Feed expense. If the crew already added this delivery, " +
  "do not add it again: record the bill under Finance as a Feed expense.";
const OWNER_HINT_TE =
  "ఇప్పుడు వచ్చిన మేతకే దీన్ని వాడండి. ధర వేస్తే మేత (FEED) ఖర్చు నమోదవుతుంది. ఈ సరుకును సిబ్బంది " +
  "ఇప్పటికే చేర్చి ఉంటే మళ్ళీ చేర్చకండి: బిల్లును ఆర్థికం విభాగంలో మేత ఖర్చుగా నమోదు చేయండి.";
const CREW_HINT_EN = "Give the bill to the owner or accountant. They record it under Finance.";
const CREW_HINT_TE =
  "బిల్లును యజమానికి లేదా అకౌంటెంట్‌కు ఇవ్వండి. వారు దాన్ని ఆర్థికం విభాగంలో నమోదు చేస్తారు.";

const ITEM = {
  id: 7,
  ingredient: "Groundnut cake",
  category: "CONCENTRATE",
  unit: "kg",
  qty_on_hand: 80,
  reorder_level: 50,
  below_reorder_level: false,
  last_purchase_price_per_kg: 42,
};

let bodies: Record<string, unknown>[];

beforeEach(() => {
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  bodies = [];
  server.use(
    http.get("/api/feeding/inventory", () => HttpResponse.json([ITEM])),
    http.post("/api/feeding/inventory/:itemId/add", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      bodies.push(body);
      return HttpResponse.json({ ...ITEM, qty_on_hand: ITEM.qty_on_hand + Number(body.qty_kg) });
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

type Layout = "table" | "card";

async function openAddStock(perms: string[] | null, layout: Layout, language: "en" | "te" = "en") {
  if (perms) server.use(permissionsHandler(perms));
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <InventoryPage />
    </LanguageProvider>,
  );
  const names = await screen.findAllByText(ITEM.ingredient);
  const holders = names.map((name) =>
    layout === "table" ? name.closest("tr") : name.closest("tr") === null ? name.parentElement?.parentElement : null,
  );
  const holder = holders.find((element) => element != null) as HTMLElement;
  expect(holder).toBeTruthy();
  const label = language === "te" ? "నిల్వ చేర్చు" : "Add stock";
  await user.click(within(holder).getByRole("button", { name: label }));
  return { user, dialog: await screen.findByRole("dialog") };
}

describe("feeding-fu-03 (independent): who reads which Add stock hint", () => {
  it.each<Layout>(["table", "card"])(
    "warns a store keeper who records money, and offers the price (%s)",
    async (layout) => {
      const { dialog } = await openAddStock(STORE_KEEPER, layout);
      expect(dialog).toHaveTextContent(OWNER_HINT_EN);
      expect(within(dialog).getByLabelText(/Price per kg/)).toBeInTheDocument();
      expect(within(dialog).queryByTestId("add-stock-price-hint")).toBeNull();
    },
  );

  it("warns the store keeper in Telugu too", async () => {
    const { dialog } = await openAddStock(STORE_KEEPER, "card", "te");
    expect(dialog).toHaveTextContent(OWNER_HINT_TE);
    expect(within(dialog).queryByTestId("add-stock-price-hint")).toBeNull();
  });

  it.each<Layout>(["table", "card"])(
    "gives the Farm Manager (no money rights) the crew's hint and no warning (%s)",
    async (layout) => {
      const { dialog } = await openAddStock(MANAGER, layout);
      expect(within(dialog).getByTestId("add-stock-price-hint")).toHaveTextContent(CREW_HINT_EN);
      expect(dialog).not.toHaveTextContent(OWNER_SENTENCE_EN);
      expect(dialog).not.toHaveTextContent("enter the price");
      expect(dialog).not.toHaveTextContent("books a Feed expense");
      expect(within(dialog).queryByLabelText(/Price per kg/)).toBeNull();
    },
  );

  it("gives the crew on a phone the Telugu hint naming ఆర్థికం, and not the owner's warning", async () => {
    const { dialog } = await openAddStock(FEEDER, "card", "te");
    expect(within(dialog).getByTestId("add-stock-price-hint")).toHaveTextContent(CREW_HINT_TE);
    expect(dialog).not.toHaveTextContent("మళ్ళీ చేర్చకండి");
    expect(dialog).not.toHaveTextContent("ధరను వారే నమోదు చేస్తారు");
  });

  it("gives the owner the warning on the phone card as on the table", async () => {
    const { dialog } = await openAddStock(null, "card");
    expect(dialog).toHaveTextContent(OWNER_HINT_EN);
  });
});

describe("feeding-fu-03 (independent): the hints send the owner where the app really is", () => {
  it("names the sidebar's Finance and the Feed expense category in both languages", () => {
    const feedEn = enumLabel("txCategory", "FEED", "en");
    const feedTe = enumLabel("txCategory", "FEED", "te");
    expect(feedEn).toBe("Feed");
    expect(feedTe).toBe("మేత");
    expect(en["feedingInventory.addStockHint"]).toContain(`under ${en["nav.finance"]} as a ${feedEn} expense`);
    expect(te["feedingInventory.addStockHint"]).toContain(`${te["nav.finance"]!} విభాగంలో ${feedTe} ఖర్చుగా`);
    expect(en["feedingInventory.priceHint"]).toContain(`under ${en["nav.finance"]}`);
    expect(te["feedingInventory.priceHint"]).toContain(`${te["nav.finance"]!} విభాగంలో`);
    // Neither hint sends anyone back to a price field any more.
    expect(en["feedingInventory.priceHint"]).not.toMatch(/price/i);
    expect(te["feedingInventory.priceHint"]).not.toContain("ధర");
  });
});

describe("feeding-fu-03 (independent): Add stock still records feed arriving now", () => {
  it("records the owner's unpriced delivery with no price", async () => {
    const { user, dialog } = await openAddStock(null, "table");
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "40");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toEqual([{ qty_kg: 40, price_per_kg: null }]));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Stock added — Groundnut cake is now at 120.0 kg.", scoped("inventory:add")),
    );
  });

  it("records the store keeper's priced delivery from the phone card", async () => {
    const { user, dialog } = await openAddStock(STORE_KEEPER, "card");
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "25");
    await user.type(within(dialog).getByLabelText(/Price per kg/), "41.5");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(bodies).toEqual([{ qty_kg: 25, price_per_kg: 41.5 }]));
  });

  it("refuses a zero quantity, so pricing a received bill here is impossible without adding stock", async () => {
    const { user, dialog } = await openAddStock(null, "table");
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "0");
    await user.type(within(dialog).getByLabelText(/Price per kg/), "42");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() =>
      expect(within(dialog).getByLabelText(/Quantity \(kg\)/)).toHaveAttribute("aria-invalid", "true"),
    );
    expect(bodies).toHaveLength(0);
    // The warning stays on screen next to the refusal.
    expect(dialog).toHaveTextContent(OWNER_SENTENCE_EN);
  });
});
