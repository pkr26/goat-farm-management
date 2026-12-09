/**
 * feeding-05 independent verification (tester round 1): the stock page's
 * alert levels and `?low=1`, aimed at what page.feeding-05.test.tsx leaves
 * open.
 *
 * - The phone card (not only the table) reads the server's low flag, shows
 *   the level or "No alerts", and offers the Alert level action.
 * - Only `?low=1` filters; any other value shows the whole store.
 * - A refused save keeps the dialog open, shows an error toast and claims
 *   no success; reopening starts from the stored level, never from an
 *   abandoned edit.
 * - In `?low=1`, turning the only low item's alerts off empties the list
 *   after the refetch.
 * - Telugu for the low filter and the card line.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { toast } from "@/lib/toast";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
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

interface Row {
  id: number;
  ingredient: string;
  category: string;
  unit: string;
  qty_on_hand: number;
  reorder_level: number | null;
  last_purchase_price_per_kg: number | null;
  below_reorder_level: boolean;
}

// The server's flag is the one rule. These two rows deliberately disagree
// with a client-side "<=" so a page that re-derived "low" would flip them.
const SOYA: Row = {
  id: 11,
  ingredient: "Soya DOC",
  category: "CONCENTRATE",
  unit: "kg",
  qty_on_hand: 50,
  reorder_level: 50,
  last_purchase_price_per_kg: 41,
  below_reorder_level: false,
};
const STOVER: Row = {
  id: 12,
  ingredient: "Dry jowar stover",
  category: "ROUGHAGE_DRY",
  unit: "kg",
  qty_on_hand: 4.5,
  reorder_level: 20,
  last_purchase_price_per_kg: null,
  below_reorder_level: true,
};
const HAULMS: Row = {
  id: 13,
  ingredient: "Groundnut haulms",
  category: "ROUGHAGE_DRY",
  unit: "kg",
  qty_on_hand: 0,
  reorder_level: null,
  last_purchase_price_per_kg: null,
  below_reorder_level: false,
};

const MANAGER = [
  "dashboard.view",
  "feeding.view",
  "feeding.manage",
  "feeding.rations",
  "tasks.view",
  "tasks.complete",
];

let stored: Row[] = [];
let patches: Array<{ id: number; body: unknown }> = [];
let refuseNext: { status: number; detail: string } | null = null;
let inventoryGets = 0;

function serve(rows: Row[]) {
  stored = rows.map((row) => ({ ...row }));
  server.use(
    http.get("/api/feeding/inventory", () => {
      inventoryGets += 1;
      return HttpResponse.json(stored);
    }),
    http.get("/api/feeding/finished-stock", () => HttpResponse.json([])),
    http.patch("/api/feeding/inventory/:itemId", async ({ params, request }) => {
      const body = (await request.json()) as { reorder_level: number | null };
      const id = Number(params.itemId);
      patches.push({ id, body });
      if (refuseNext) {
        const refusal = refuseNext;
        refuseNext = null;
        return HttpResponse.json({ detail: refusal.detail }, { status: refusal.status });
      }
      const index = stored.findIndex((row) => row.id === id);
      const level = body.reorder_level;
      const next = {
        ...stored[index],
        reorder_level: level,
        below_reorder_level: level !== null && stored[index].qty_on_hand < level,
      };
      stored[index] = next;
      return HttpResponse.json(next);
    }),
  );
}

function stockTable(): HTMLElement {
  return document.querySelector('[class~="md:block"] table') as HTMLElement;
}

function phoneCards(): HTMLElement {
  return document.querySelector('[class~="md:hidden"]') as HTMLElement;
}

function rowOf(name: string): HTMLElement {
  return within(stockTable()).getByText(name).closest("tr") as HTMLElement;
}

function cardOf(name: string): HTMLElement {
  return within(phoneCards()).getByText(name).closest("[data-low]") as HTMLElement;
}

async function render(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <InventoryPage />
    </LanguageProvider>,
  );
}

beforeEach(() => {
  nav.params = new URLSearchParams();
  patches = [];
  refuseNext = null;
  inventoryGets = 0;
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
});

describe("the phone card", () => {
  it("reads the server's low flag, shows the level or No alerts, and offers the action", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([SOYA, STOVER, HAULMS]);
    await render();
    await waitFor(() => expect(phoneCards()).not.toBeNull());
    await within(phoneCards()).findByText("Soya DOC");

    // Exactly at its level: the server says not low, and so does the card.
    expect(cardOf("Soya DOC")).toHaveAttribute("data-low", "false");
    expect(cardOf("Dry jowar stover")).toHaveAttribute("data-low", "true");
    expect(cardOf("Groundnut haulms")).toHaveAttribute("data-low", "false");
    expect(within(cardOf("Dry jowar stover")).getByText("low")).toBeInTheDocument();
    expect(within(cardOf("Soya DOC")).queryByText("low")).toBeNull();

    expect(cardOf("Dry jowar stover")).toHaveTextContent("Alert below 20.0 kg");
    expect(cardOf("Groundnut haulms")).toHaveTextContent("No alerts");
    expect(cardOf("Groundnut haulms")).not.toHaveTextContent("Alert below");

    // The touch-size action is on the card too, beside Add stock.
    const card = cardOf("Groundnut haulms");
    expect(within(card).getByRole("button", { name: "Add stock" })).toBeEnabled();
    expect(
      within(card).getByRole("button", { name: "Alert level for Groundnut haulms" }),
    ).toBeEnabled();

    // The table agrees row for row.
    expect(rowOf("Soya DOC")).toHaveAttribute("data-low", "false");
    expect(rowOf("Dry jowar stover")).toHaveAttribute("data-low", "true");
  });

  it("speaks Telugu on the card line", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([STOVER, HAULMS]);
    await render("te");
    await waitFor(() => expect(phoneCards()).not.toBeNull());
    await within(phoneCards()).findByText("Dry jowar stover");
    expect(cardOf("Dry jowar stover")).toHaveTextContent("20.0 కిలోల కంటే తగ్గితే హెచ్చరిక");
    expect(cardOf("Groundnut haulms")).toHaveTextContent("హెచ్చరికలు వద్దు");
  });
});

describe("?low", () => {
  it.each(["0", "true", "yes", ""])("low=%j shows the whole store", async (value) => {
    nav.params = new URLSearchParams(`low=${value}`);
    serve([SOYA, STOVER, HAULMS]);
    await render();
    await waitFor(() => expect(stockTable()).not.toBeNull());
    await within(stockTable()).findByText("Soya DOC");
    for (const name of ["Soya DOC", "Dry jowar stover", "Groundnut haulms"]) {
      expect(within(stockTable()).getByText(name)).toBeInTheDocument();
    }
    expect(screen.queryByTestId("low-stock-filter")).toBeNull();
  });

  it("filters on the server flag, not on the numbers", async () => {
    nav.params = new URLSearchParams("low=1");
    serve([SOYA, STOVER, HAULMS]);
    await render();
    await waitFor(() => expect(stockTable()).not.toBeNull());
    await within(stockTable()).findByText("Dry jowar stover");
    // Soya sits exactly at its level: a client "<=" would have listed it.
    expect(screen.queryAllByText("Soya DOC")).toHaveLength(0);
    expect(screen.queryAllByText("Groundnut haulms")).toHaveLength(0);
    // The crew can still receive the delivery from the filtered view.
    expect(within(rowOf("Dry jowar stover")).getByRole("button", { name: "Add stock" })).toBeEnabled();
  });

  it("empties after the only low item's alerts are turned off", async () => {
    nav.params = new URLSearchParams("low=1");
    server.use(permissionsHandler(MANAGER));
    serve([SOYA, STOVER, HAULMS]);
    const user = userEvent.setup();
    await render();
    await waitFor(() => expect(stockTable()).not.toBeNull());
    await within(stockTable()).findByText("Dry jowar stover");
    const before = inventoryGets;

    await user.click(
      within(rowOf("Dry jowar stover")).getByRole("button", {
        name: "Alert level for Dry jowar stover",
      }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "No alerts" }));

    await waitFor(() => expect(patches).toEqual([{ id: 12, body: { reorder_level: null } }]));
    await waitFor(() => expect(inventoryGets).toBeGreaterThan(before));
    expect(await screen.findByText("Nothing is below its alert level now.")).toBeInTheDocument();
  });

  it("speaks Telugu in the filtered view", async () => {
    nav.params = new URLSearchParams("low=1");
    serve([SOYA]);
    await render("te");
    expect(
      await screen.findByText("ఇప్పుడు ఏదీ హెచ్చరిక స్థాయి కంటే తక్కువ లేదు."),
    ).toBeInTheDocument();
    const banner = screen.getByTestId("low-stock-filter");
    expect(banner).toHaveTextContent("హెచ్చరిక స్థాయి కంటే తక్కువ ఉన్నవి మాత్రమే చూపిస్తున్నాం.");
    expect(within(banner).getByRole("link", { name: "మొత్తం నిల్వ చూపించు" })).toHaveAttribute(
      "href",
      "/feeding/inventory",
    );
  });
});

describe("the Alert level dialog", () => {
  async function openFor(user: ReturnType<typeof userEvent.setup>, name: string) {
    await user.click(within(rowOf(name)).getByRole("button", { name: `Alert level for ${name}` }));
    return screen.findByRole("dialog");
  }

  it("keeps the dialog open and saves nothing when the save is refused", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([STOVER]);
    const user = userEvent.setup();
    await render();
    await waitFor(() => expect(stockTable()).not.toBeNull());
    await within(stockTable()).findByText("Dry jowar stover");

    refuseNext = { status: 403, detail: "Missing permission: feeding.rations" };
    const dialog = await openFor(user, "Dry jowar stover");
    const input = within(dialog).getByLabelText("Alert when stock is below (kg)");
    await user.clear(input);
    await user.type(input, "35");
    await user.click(within(dialog).getByRole("button", { name: "Save level" }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(stored[0].reorder_level).toBe(20);

    // A retry from the same dialog goes through.
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save level" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Dry jowar stover: alert below 35.0 kg.", scoped("inventory:reorder")),
    );
    expect(patches.map((patch) => patch.body)).toEqual([
      { reorder_level: 35 },
      { reorder_level: 35 },
    ]);
  });

  it("reopens on the stored level after an abandoned edit", async () => {
    server.use(permissionsHandler(MANAGER));
    serve([STOVER]);
    const user = userEvent.setup();
    await render();
    await waitFor(() => expect(stockTable()).not.toBeNull());
    await within(stockTable()).findByText("Dry jowar stover");

    let dialog = await openFor(user, "Dry jowar stover");
    const input = within(dialog).getByLabelText("Alert when stock is below (kg)");
    await user.clear(input);
    await user.type(input, "999");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    dialog = await openFor(user, "Dry jowar stover");
    expect(within(dialog).getByLabelText("Alert when stock is below (kg)")).toHaveValue(20);
    expect(patches).toEqual([]);
  });

  it("is offered to the owner, whatever the role list says", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ is_owner: true, permissions: ALL_PERMISSIONS }),
      ),
    );
    serve([HAULMS]);
    const user = userEvent.setup();
    await render();
    await waitFor(() => expect(stockTable()).not.toBeNull());
    await within(stockTable()).findByText("Groundnut haulms");
    const dialog = await openFor(user, "Groundnut haulms");
    const input = within(dialog).getByLabelText("Alert when stock is below (kg)");
    // Groundnut haulms is not a small-inclusion ingredient: no 10 kg hint.
    expect(input).not.toHaveAttribute("placeholder");
    await user.type(input, "0.001");
    await user.click(within(dialog).getByRole("button", { name: "Save level" }));
    await waitFor(() => expect(patches).toEqual([{ id: 13, body: { reorder_level: 0.001 } }]));
  });

  it("offers nothing to a read-only viewer of the stock", async () => {
    server.use(permissionsHandler(["dashboard.view", "feeding.view", "tasks.view"]));
    serve([STOVER, HAULMS]);
    await render();
    await waitFor(() => expect(stockTable()).not.toBeNull());
    await within(stockTable()).findByText("Dry jowar stover");
    expect(screen.queryAllByRole("button", { name: /^Alert level for/ })).toHaveLength(0);
    expect(screen.queryAllByRole("button", { name: "Add stock" })).toHaveLength(0);
    // The level is still visible, read-only.
    expect(within(rowOf("Dry jowar stover")).getByText("20.0")).toBeInTheDocument();
    expect(within(rowOf("Groundnut haulms")).getByText("No alerts")).toBeInTheDocument();
  });
});
