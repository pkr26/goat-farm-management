/**
 * ui-bug-02 independent verification (round 3): the recipe catalog's load
 * failure (UI-069).
 *
 * Earlier rounds pinned the frame (header and tabs) around the failure in
 * English. These cases cover the Telugu feeder, the failure never passing
 * for "No recipes configured.", and Retry handing the page back to the real
 * catalog with the error gone.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import RecipesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/recipes",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function errorStates(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[role="alert"][data-tone="error"]'));
}

describe("recipe catalog load failure (ui-bug-02 independent, round 3)", () => {
  it("is an error, never 'No recipes configured.', and Retry brings the catalog back", async () => {
    let available = false;
    server.use(
      http.get("/api/feeding/recipes", () =>
        available
          ? HttpResponse.json({ recipes: [], allocation: [] })
          : HttpResponse.json({ detail: "Recipe store unavailable" }, { status: 503 }),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(<RecipesPage />);

    await waitFor(() => expect(errorStates()).toHaveLength(1));
    const alert = errorStates()[0];
    expect(alert).toHaveTextContent("Recipe store unavailable");
    expect(screen.queryByText("No recipes configured.")).not.toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "Feeding sections" });
    expect(within(tabs).getByRole("link", { name: "Recipes" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("link", { name: "Inventory" })).toHaveAttribute("href", "/feeding/inventory");

    available = true;
    await user.click(within(alert).getByRole("button", { name: "Retry recipes" }));

    // The catalog loaded empty: now, and only now, the empty state shows.
    expect(await screen.findByText("No recipes configured.")).toBeInTheDocument();
    expect(errorStates()).toHaveLength(0);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("navigation", { name: "Feeding sections" })).toBeInTheDocument();
  });

  it("speaks Telugu around the failure for a Telugu feeder", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(http.get("/api/feeding/recipes", () => HttpResponse.error()));
    renderWithProviders(
      <LanguageProvider>
        <RecipesPage />
      </LanguageProvider>,
    );

    await waitFor(() => expect(errorStates()).toHaveLength(1));
    const alert = errorStates()[0];
    expect(alert).toHaveTextContent("ఏదో తప్పు జరిగింది.");
    expect(alert).toHaveTextContent("రెసిపీలు లోడ్ కాలేదు.");
    expect(within(alert).getByRole("button", { name: "రెసిపీలు మళ్లీ ప్రయత్నించు" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "TMR రెసిపీలు" })).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "మేత విభాగాలు" });
    expect(within(tabs).getByRole("link", { name: "నిల్వ" })).toHaveAttribute("href", "/feeding/inventory");
    expect(within(tabs).getByRole("link", { name: "నేటి ప్రణాళిక" })).toHaveAttribute("href", "/feeding");
    expect(screen.queryByText("ఏ రెసిపీలు సెట్ చేయలేదు.")).not.toBeInTheDocument();
  });

  it("shows the tabs but no alert while the catalog is still loading", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.get("/api/feeding/recipes", async () => {
        await gate;
        return HttpResponse.json({ recipes: [], allocation: [] });
      }),
    );
    renderWithProviders(<RecipesPage />);

    expect(await screen.findByText("Loading recipes…")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Feeding sections" })).toBeInTheDocument();
    expect(errorStates()).toHaveLength(0);
    release();
    expect(await screen.findByText("No recipes configured.")).toBeInTheDocument();
  });
});
