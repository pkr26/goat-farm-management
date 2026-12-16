/**
 * duties-06 (product-ux-gaps-2): on a pinned shed tablet, the app shell's
 * Logout goes to the PIN pad.
 *
 * A vet who opens a scan or kidding duty from the tablet lands in this shell.
 * Its Logout went to the email/password page (/login), which PIN-only workers
 * cannot use, and an installed tablet has no address bar to reach the PIN
 * pad: the next worker could not sign in without relaunching the app. On a
 * tablet a manager pinned to a farm (herdly.tabletFarm), both Logout buttons
 * (the header's, and the account dialog's on a phone-width screen) now go to
 * /worker/login. The sign-out itself is unchanged: the server is still asked
 * to end the session (security-07), and the pin is never touched (only a
 * manager unpins a tablet, security-02).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { AppLayoutClient as AppLayout } from "./app-layout-client";

const { replaceMock } = vi.hoisted(() => ({ replaceMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams("breeding_id=1&returnTo=%2Fworker"),
  useParams: () => ({}),
}));

const TABLET_FARM_KEY = "herdly.tabletFarm";

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

let logoutCalls: number;

beforeEach(() => {
  replaceMock.mockReset();
  logoutCalls = 0;
  server.use(
    http.post("/api/auth/logout", () => {
      logoutCalls += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
});

async function renderShell() {
  const user = userEvent.setup();
  renderWithProviders(<AppLayout defaultOpen={true}>{null}</AppLayout>);
  await screen.findByText("Test Goat Farm");
  return user;
}

describe("duties-06: Logout on a pinned shed tablet", () => {
  it("goes to the PIN pad, still ends the session on the server and keeps the pin", async () => {
    window.localStorage.setItem(TABLET_FARM_KEY, "1");
    const user = await renderShell();

    await user.click(screen.getByRole("button", { name: "Logout" }));

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/worker/login"));
    expect(replaceMock).not.toHaveBeenCalledWith("/login");
    await waitFor(() => expect(logoutCalls).toBe(1));
    expect(window.localStorage.getItem(TABLET_FARM_KEY)).toBe("1");
    expect(window.localStorage.getItem("goatfarm.farmId")).toBeNull();
  });

  it("goes to the PIN pad from the account dialog's Logout too", async () => {
    window.localStorage.setItem(TABLET_FARM_KEY, "1");
    const user = await renderShell();

    await user.click(screen.getByRole("button", { name: /Account/ }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Logout" }));

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/worker/login"));
    expect(replaceMock).not.toHaveBeenCalledWith("/login");
    expect(window.localStorage.getItem(TABLET_FARM_KEY)).toBe("1");
  });

  it("keeps the email sign-in page for a device that is not a pinned tablet", async () => {
    const user = await renderShell();

    await user.click(screen.getByRole("button", { name: "Logout" }));

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
    expect(replaceMock).not.toHaveBeenCalledWith("/worker/login");
    await waitFor(() => expect(logoutCalls).toBe(1));
  });

  it("treats a corrupt pin as no pin", async () => {
    window.localStorage.setItem(TABLET_FARM_KEY, "not-a-farm");
    const user = await renderShell();

    await user.click(screen.getByRole("button", { name: "Logout" }));

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
  });
});
