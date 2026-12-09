/**
 * feeding-05: each ingredient's alert level, and the `?low=1` view the Farm
 * Manager's "Buy feed" duty links to.
 *
 * - The low flag is the server's `below_reorder_level` (stock strictly below
 *   a set level); the page never compares the numbers itself.
 * - `?low=1` lists only the low items, says so, and offers the whole store.
 * - Holders of feeding.rations (the Farm Manager, the owner) get an "Alert
 *   level" action per row that PATCHes the level, or clears it with "No
 *   alerts"; the feed crew (feeding.manage alone) does not.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { toast } from "@/lib/toast";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

import InventoryPage from "./page";

const nav = vi.hoisted(() => ({ params: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/inventory",
  useSearchParams: () => nav.params,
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
const MINERAL = {
  id: 5,
  ingredient: "Mineral mix",
  category: "CONCENTRATE",
  unit: "kg",
  qty_on_hand: 0,
  reorder_level: null,
  last_purchase_price_per_kg: null,
  below_reorder_level: false,
};

const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "tasks.view", "tasks.complete"];
const MANAGER = [...FEEDER, "feeding.rations", "purchases.view", "purchases.manage"];

let patches: Array<{ id: string; body: unknown }> = [];

function serve(items: unknown[]) {
  server.use(
    http.get("/api/feeding/inventory", () => HttpResponse.json(items)),
    http.get("/api/feeding/finished-stock", () => HttpResponse.json([])),
    http.patch("/api/feeding/inventory/:itemId", async ({ params, request }) => {
      const body = (await request.json()) as { reorder_level: number | null };
      patches.push({ id: String(params.itemId), body });
      const item = (items as Array<typeof MAIZE | typeof MINERAL>).find(
        (row) => row.id === Number(params.itemId),
      )!;
      const level = body.reorder_level;
      return HttpResponse.json({
        ...item,
        reorder_level: level,
        below_reorder_level: level !== null && item.qty_on_hand < level,
      });
    }),
  );
}

function stockTable(): HTMLElement {
  return document.querySelector('[class~="md:block"] table') as HTMLElement;
}

function rowOf(name: string): HTMLElement {
  return within(stockTable()).getByText(name).closest("tr") as HTMLElement;
}

async function render(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <InventoryPage />
    </LanguageProvider>,
  );
  await waitFor(() => expect(stockTable()).not.toBeNull());
}

beforeEach(() => {
  nav.params = new URLSearchParams();
  patches = [];
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
});

describe("?low=1 — the Buy feed duty's Open stock link", () => {
  it("lists only the items the server flags below their alert level", async () => {
    nav.params = new URLSearchParams("low=1");
    serve([MAIZE, SALT, MINERAL]);
    await render();
    await screen.findAllByText("Crushed maize");

    const table = stockTable();
    expect(within(table).getByText("Crushed maize")).toBeInTheDocument();
    // Exactly at its level (not below) and no level at all: not listed.
    expect(within(table).queryByText("Salt")).toBeNull();
    expect(within(table).queryByText("Mineral mix")).toBeNull();
    expect(screen.queryAllByText("Salt")).toHaveLength(0);

    const banner = screen.getByTestId("low-stock-filter");
    expect(banner).toHaveTextContent("Showing only items below their alert level.");
    expect(within(banner).getByRole("link", { name: "Show all stock" })).toHaveAttribute(
      "href",
      "/feeding/inventory",
    );
  });

  it("says nothing is low when every item is above its level", async () => {
    nav.params = new URLSearchParams("low=1");
    serve([SALT, MINERAL]);
    renderWithProviders(<InventoryPage />);
    expect(await screen.findByText("Nothing is below its alert level now.")).toBeInTheDocument();
    expect(screen.queryByText("No feed inventory items yet.")).toBeNull();
  });

  it("shows the whole store without the flag", async () => {
    serve([MAIZE, SALT, MINERAL]);
    await render();
    await screen.findAllByText("Crushed maize");
    for (const name of ["Crushed maize", "Salt", "Mineral mix"]) {
      expect(within(stockTable()).getByText(name)).toBeInTheDocument();
    }
    expect(screen.queryByTestId("low-stock-filter")).toBeNull();
    expect(rowOf("Crushed maize")).toHaveAttribute("data-low", "true");
    expect(rowOf("Salt")).toHaveAttribute("data-low", "false");
    // A null level reads as an explicit choice.
    expect(within(rowOf("Mineral mix")).getByText("No alerts")).toBeInTheDocument();
  });
});

describe("the Alert level action", () => {
  it("is the Farm Manager's, not the feed crew's", async () => {
    server.use(permissionsHandler(FEEDER));
    serve([MAIZE]);
    await render();
    await screen.findAllByText("Crushed maize");
    expect(screen.queryAllByRole("button", { name: /^Alert level for/ })).toHaveLength(0);
    // The crew still receives stock.
    expect(within(rowOf("Crushed maize")).getByRole("button", { name: "Add stock" })).toBeEnabled();
  });

  it("saves a level in kg and refetches the stock", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([MAIZE, MINERAL]);
    const user = userEvent.setup();
    await render();
    await screen.findAllByText("Mineral mix");

    await user.click(
      within(rowOf("Mineral mix")).getByRole("button", { name: "Alert level for Mineral mix" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("Alert level — Mineral mix");
    const input = within(dialog).getByLabelText("Alert when stock is below (kg)");
    // A suggestion for a small-inclusion ingredient, never a stored value.
    expect(input).toHaveAttribute("placeholder", "10");
    expect(input).toHaveValue(null);
    await user.type(input, "12.345");
    await user.click(within(dialog).getByRole("button", { name: "Save level" }));

    await waitFor(() => expect(patches).toEqual([{ id: "5", body: { reorder_level: 12.345 } }]));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Mineral mix: alert below 12.345 kg.", scoped("inventory:reorder")),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("turns alerts off with No alerts", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([MAIZE]);
    const user = userEvent.setup();
    await render();
    await screen.findAllByText("Crushed maize");

    await user.click(
      within(rowOf("Crushed maize")).getByRole("button", { name: "Alert level for Crushed maize" }),
    );
    const dialog = await screen.findByRole("dialog");
    // The stored level is the starting value.
    expect(within(dialog).getByLabelText("Alert when stock is below (kg)")).toHaveValue(50);
    expect(within(dialog).getByLabelText("Alert when stock is below (kg)")).not.toHaveAttribute(
      "placeholder",
    );
    await user.click(within(dialog).getByRole("button", { name: "No alerts" }));
    await waitFor(() => expect(patches).toEqual([{ id: "3", body: { reorder_level: null } }]));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Crushed maize: alerts turned off.", scoped("inventory:reorder")),
    );
  });

  it("offers No alerts only when a level is set", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([MINERAL]);
    const user = userEvent.setup();
    await render();
    await screen.findAllByText("Mineral mix");
    await user.click(
      within(rowOf("Mineral mix")).getByRole("button", { name: "Alert level for Mineral mix" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "No alerts" })).toBeDisabled();
  });

  it.each([
    ["", "Enter a level, or choose No alerts"],
    ["0", "The level must be more than 0 kg"],
    ["-4", "The level must be more than 0 kg"],
    ["1000000.5", "The level cannot exceed 1,000,000 kg"],
    ["1.0005", "Use at most 3 decimal places (whole grams)"],
  ])("refuses %j before anything is sent", async (typed, message) => {
    server.use(permissionsHandler(MANAGER));
    serve([MAIZE]);
    const user = userEvent.setup();
    await render();
    await screen.findAllByText("Crushed maize");
    await user.click(
      within(rowOf("Crushed maize")).getByRole("button", { name: "Alert level for Crushed maize" }),
    );
    const dialog = await screen.findByRole("dialog");
    const input = within(dialog).getByLabelText("Alert when stock is below (kg)");
    await user.clear(input);
    if (typed) await user.type(input, typed);
    await user.click(within(dialog).getByRole("button", { name: "Save level" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(message);
    expect(patches).toEqual([]);
  });

  it("speaks Telugu on the tablet", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([MINERAL]);
    const user = userEvent.setup();
    await render("te");
    await screen.findAllByText("Mineral mix");
    expect(within(rowOf("Mineral mix")).getByText("హెచ్చరికలు వద్దు")).toBeInTheDocument();
    await user.click(
      within(rowOf("Mineral mix")).getByRole("button", { name: "Mineral mix హెచ్చరిక స్థాయి" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("నిల్వ ఇంత కంటే తగ్గితే హెచ్చరించు (కిలోలు)")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "హెచ్చరికలు వద్దు" })).toBeInTheDocument();
  });
});
