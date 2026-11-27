/**
 * ui-bug-02 independent verification (round 1): the animal profile's load
 * failure (UI-069) now renders under the page header. It must keep exactly
 * one page heading, the way back, and a Retry that reloads the profile; the
 * lifetime P&L card's own failure stays an inline error inside the card.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

const nav = vi.hoisted(() => ({ id: "41", search: "" }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => `/animals/${nav.id}`,
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({ id: nav.id }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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
  nav.id = "41";
  nav.search = "";
});

describe("animal profile load failure (ui-bug-02 independent)", () => {
  it("keeps one page heading, the way back and a Retry inside one error state", async () => {
    let reads = 0;
    server.use(
      http.get("/api/animals/41", () => {
        reads += 1;
        return HttpResponse.json({ detail: "Profile query failed" }, { status: 500 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<AnimalProfilePage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const states = document.querySelectorAll<HTMLElement>('[role="alert"][data-tone="error"]');
    expect(states).toHaveLength(1);
    const alert = states[0];
    expect(alert).toHaveTextContent("Profile query failed");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Animal" })).toBeInTheDocument();

    const back = within(alert).getByRole("link", { name: "Back to animals" });
    expect(back).toHaveAttribute("href", "/animals");
    expect(back.className.split(/\s+/)).toContain("min-h-11");

    const before = reads;
    await user.click(within(alert).getByRole("button", { name: "Retry animal profile" }));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
  });

  it("shows a missing animal as an error with the server's reason, not as an empty profile", async () => {
    server.use(
      http.get("/api/animals/41", () => HttpResponse.json({ detail: "Animal not found" }, { status: 404 })),
    );
    renderWithProviders(<AnimalProfilePage />);

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    expect(alert).toHaveTextContent("Animal not found");
    expect(within(alert).getByRole("link", { name: "Back to animals" })).toBeInTheDocument();
  });
});
