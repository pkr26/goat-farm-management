/**
 * ui-bug-02 independent verification (round 1): load failures across the
 * console pages (UI-069).
 *
 * The implementer pinned the four section pages in English with a network
 * failure. These cases cover what that leaves out: a server failure whose
 * own phrase must still reach the error state, the tabs actually pointing at
 * the sibling pages (a feeder whose plan fails must still reach Inventory),
 * the active tab, a single page heading, the Telugu console, and the other
 * load-error sites the spec lists (tasks, owner, animals, screening).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalsPage from "./animals/page";
import FeedingPage from "./feeding/page";
import FinancePage from "./finance/page";
import OwnerPage from "./owner/page";
import ScreeningPage from "./screening/page";
import TasksPage from "./tasks/page";

const nav = vi.hoisted(() => ({
  pathname: "/feeding",
  search: "",
  replace: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: nav.replace, prefetch: vi.fn() }),
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO;
});

beforeEach(() => {
  window.localStorage.clear();
  nav.pathname = "/feeding";
  nav.search = "";
  nav.replace.mockClear();
  nav.push.mockClear();
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function errorState(): HTMLElement {
  const states = Array.from(document.querySelectorAll<HTMLElement>('[role="alert"][data-tone="error"]'));
  expect(states).toHaveLength(1);
  return states[0];
}

describe("section pages keep their frame around a server failure", () => {
  it("/feeding shows the server's own reason and links every tab, Inventory included", async () => {
    nav.pathname = "/feeding";
    let reads = 0;
    server.use(
      http.get("/api/feeding/plan", () => {
        reads += 1;
        return HttpResponse.json({ detail: "Plan service down" }, { status: 500 });
      }),
      http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    );
    const user = userEvent.setup();
    renderWithProviders(<FeedingPage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = errorState();
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).toHaveTextContent("Plan service down");

    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Feeding — today" })).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "Feeding sections" });
    expect(within(tabs).getByRole("link", { name: "Today's plan" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("link", { name: "Recipes" })).toHaveAttribute("href", "/feeding/recipes");
    expect(within(tabs).getByRole("link", { name: "Inventory" })).toHaveAttribute("href", "/feeding/inventory");
    // The tabs sit outside the alert, so they are not announced as the error.
    expect(alert).not.toContainElement(tabs);

    const before = reads;
    await user.click(within(alert).getByRole("button", { name: "Retry feeding plan" }));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
  });

  it("/feeding speaks Telugu around the failure for a Telugu feeder", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    nav.pathname = "/feeding";
    server.use(
      http.get("/api/feeding/plan", () => HttpResponse.error()),
      http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    );
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = errorState();
    expect(alert).toHaveTextContent("ఏదో తప్పు జరిగింది.");
    expect(alert).toHaveTextContent("మేత ప్రణాళిక లోడ్ కాలేదు.");
    expect(within(alert).getByRole("button", { name: "మేత ప్రణాళిక మళ్లీ ప్రయత్నించు" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "మేత — నేడు" })).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "మేత విభాగాలు" });
    expect(within(tabs).getByRole("link", { name: "నిల్వ" })).toHaveAttribute("href", "/feeding/inventory");
  });

  it("/finance keeps Insurance one tap away and marks Ledger as the current tab", async () => {
    nav.pathname = "/finance";
    server.use(http.get("/api/finance", () => HttpResponse.json({ detail: "Ledger offline" }, { status: 503 })));
    renderWithProviders(<FinancePage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = errorState();
    expect(alert).toHaveTextContent("Ledger offline");
    expect(within(alert).getByRole("button", { name: "Retry finance" })).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "Finance sections" });
    expect(within(tabs).getByRole("link", { name: "Ledger" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("link", { name: "Insurance" })).toHaveAttribute("href", "/finance/insurance");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});

describe("the other load-error sites are error states, never empty states", () => {
  it("/tasks keeps its header and retries the board", async () => {
    nav.pathname = "/tasks";
    let reads = 0;
    server.use(
      http.get("/api/tasks", () => {
        reads += 1;
        return HttpResponse.json({ detail: "Board unavailable" }, { status: 503 });
      }),
      http.get("/api/team", () => HttpResponse.json({ members: [], roles: [], total: 0 })),
    );
    const user = userEvent.setup();
    renderWithProviders(<TasksPage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = errorState();
    expect(alert).toHaveTextContent("Board unavailable");
    expect(screen.getByRole("heading", { level: 1, name: "Tasks" })).toBeInTheDocument();
    const before = reads;
    await user.click(within(alert).getByRole("button", { name: "Retry tasks" }));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
  });

  it("/owner shows a failed overview as an error with Retry, not the no-farms state", async () => {
    nav.pathname = "/owner";
    let overviewReads = 0;
    server.use(
      http.get("/api/owner/overview", () => {
        overviewReads += 1;
        return HttpResponse.json({ detail: "Unavailable" }, { status: 503 });
      }),
      http.get("/api/owner/benchmarks", () => HttpResponse.json({ days: 90, farms: [] })),
    );
    const user = userEvent.setup();
    renderWithProviders(<OwnerPage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = errorState();
    expect(alert).toHaveTextContent("Could not load the cross-farm overview.");
    expect(alert.querySelector("svg.lucide-chart-column, svg.lucide-bar-chart-3")).toBeNull();
    const before = overviewReads;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(overviewReads).toBeGreaterThan(before));
  });

  it("/animals keeps Clear filters inside the error when filters are active", async () => {
    nav.pathname = "/animals";
    nav.search = "sex=F";
    server.use(http.get("/api/animals", () => HttpResponse.json({ detail: "Herd service down" }, { status: 500 })));
    renderWithProviders(<AnimalsPage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = errorState();
    expect(alert).toHaveTextContent("Herd service down");
    expect(within(alert).getByRole("button", { name: "Retry animals" })).toBeInTheDocument();
    const clear = within(alert).getByRole("button", { name: "Clear filters" });
    expect(clear.className.split(/\s+/)).toContain("h-11");
    await userEvent.setup().click(clear);
    await waitFor(() => expect(nav.replace).toHaveBeenCalled());
    const target = String(nav.replace.mock.calls.at(-1)?.[0] ?? "");
    expect(target).not.toMatch(/sex=/);
  });

  it("/screening shows a failed photo list as an error with Retry", async () => {
    nav.pathname = "/screening";
    let reads = 0;
    server.use(
      http.get("/api/screening/images", () => {
        reads += 1;
        return HttpResponse.json({ detail: "Photos unavailable" }, { status: 503 });
      }),
      http.get("/api/screening/stats", () => HttpResponse.json({ providers: [] })),
    );
    const user = userEvent.setup();
    renderWithProviders(<ScreeningPage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = errorState();
    expect(alert).toHaveTextContent("Could not load the screening photos.");
    const before = reads;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
  });
});
