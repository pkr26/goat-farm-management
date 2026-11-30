/**
 * UI-069 (ui-bug-02): when a section page's main query fails, the failure
 * renders INSIDE the page's header and section tabs. A feeder whose plan
 * fails can still hop to Inventory, and an accountant whose ledger fails can
 * still reach Insurance. The failure itself is an error state (role=alert,
 * data-tone=error) with the page's own Retry, never a bare line of text.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse, type JsonBodyType } from "msw";
import type { ComponentType } from "react";
import { describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FeedingPage from "./feeding/page";
import RecipesPage from "./feeding/recipes/page";
import FinancePage from "./finance/page";
import InsurancePage from "./finance/insurance/page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const RECIPES = { recipes: [], allocation: [] };
const HISTORY = { records: [], total: 0, limit: 25, offset: 0 };

interface Case {
  name: string;
  Page: ComponentType;
  failing: string;
  others: Record<string, JsonBodyType>;
  title: string;
  nav: string;
  tabs: string[];
  message: string;
  retry: string;
}

const CASES: Case[] = [
  {
    name: "/feeding",
    Page: FeedingPage,
    failing: "/api/feeding/plan",
    others: { "/api/feeding/recipes": RECIPES, "/api/feeding/records": HISTORY },
    title: "Feeding — today",
    nav: "Feeding sections",
    tabs: ["Today's plan", "Recipes", "Inventory"],
    message: "Could not load the feeding plan.",
    retry: "Retry feeding plan",
  },
  {
    name: "/feeding/recipes",
    Page: RecipesPage,
    failing: "/api/feeding/recipes",
    others: {},
    title: "TMR recipes",
    nav: "Feeding sections",
    tabs: ["Today's plan", "Recipes", "Inventory"],
    message: "Could not load recipes.",
    retry: "Retry recipes",
  },
  {
    name: "/finance",
    Page: FinancePage,
    failing: "/api/finance",
    others: {},
    title: "Finance",
    nav: "Finance sections",
    tabs: ["Ledger", "Insurance"],
    message: "Could not load finance.",
    retry: "Retry finance",
  },
  {
    name: "/finance/insurance",
    Page: InsurancePage,
    failing: "/api/finance/insurance",
    others: {},
    title: "Insurance",
    nav: "Finance sections",
    tabs: ["Ledger", "Insurance"],
    message: "Could not load the insurance register.",
    retry: "Retry insurance",
  },
];

describe.each(CASES)("$name load failure", ({ Page, failing, others, title, nav, tabs, message, retry }) => {
  it("keeps the page header and section tabs around a retryable error state", async () => {
    let reads = 0;
    server.use(
      // A network failure, so the page's own "could not load" copy shows
      // (an ApiError would be mapped to the server's phrase instead).
      http.get(failing, () => {
        reads += 1;
        return HttpResponse.error();
      }),
      ...Object.entries(others).map(([path, body]) =>
        http.get(path, () => HttpResponse.json(body)),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(<Page />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    expect(alert).toHaveTextContent(message);

    expect(screen.getByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    const sections = screen.getByRole("navigation", { name: nav });
    for (const tab of tabs) {
      expect(within(sections).getByRole("link", { name: tab })).toBeInTheDocument();
    }

    const before = reads;
    await user.click(within(alert).getByRole("button", { name: retry }));
    await vi.waitFor(() => expect(reads).toBeGreaterThan(before));
  });
});
