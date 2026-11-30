/**
 * ui-bug-02 independent verification (round 3): the insurance register's
 * load failure (UI-069).
 *
 * Earlier rounds pinned the frame around the failure in English. These
 * cases cover the Telugu console, the failure never passing for "No policies
 * registered.", the Ledger tab staying one tap away, and Retry handing the
 * page back to the real register.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import InsurancePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/finance/insurance",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
});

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

describe("insurance register load failure (ui-bug-02 independent, round 3)", () => {
  it("is an error, never 'No policies registered.', keeps Ledger reachable, and Retry recovers", async () => {
    let available = false;
    server.use(
      http.get("/api/finance/insurance", () =>
        available
          ? HttpResponse.json({ policies: [], total: 0, limit: 25, offset: 0 })
          : HttpResponse.error(),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(<InsurancePage />);

    await waitFor(() => expect(errorStates()).toHaveLength(1));
    const alert = errorStates()[0];
    expect(alert).toHaveTextContent("Could not load the insurance register.");
    expect(screen.queryByText("No policies registered.")).not.toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "Finance sections" });
    expect(within(tabs).getByRole("link", { name: "Insurance" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("link", { name: "Ledger" })).toHaveAttribute("href", "/finance");
    expect(alert).not.toContainElement(tabs);

    available = true;
    await user.click(within(alert).getByRole("button", { name: "Retry insurance" }));
    expect(await screen.findByText("No policies registered.")).toBeInTheDocument();
    expect(errorStates()).toHaveLength(0);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("speaks Telugu around the failure", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(http.get("/api/finance/insurance", () => HttpResponse.error()));
    renderWithProviders(
      <LanguageProvider>
        <InsurancePage />
      </LanguageProvider>,
    );

    await waitFor(() => expect(errorStates()).toHaveLength(1));
    const alert = errorStates()[0];
    expect(alert).toHaveTextContent("ఏదో తప్పు జరిగింది.");
    expect(alert).toHaveTextContent("భీమా రిజిస్టర్ లోడ్ కాలేదు.");
    expect(within(alert).getByRole("button", { name: "భీమా మళ్లీ ప్రయత్నించు" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "భీమా" })).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "ఆర్థిక విభాగాలు" });
    expect(within(tabs).getByRole("link", { name: "లెడ్జర్" })).toHaveAttribute("href", "/finance");
    expect(screen.queryByText("ఏ పాలసీలు నమోదు కాలేదు.")).not.toBeInTheDocument();
  });
});
