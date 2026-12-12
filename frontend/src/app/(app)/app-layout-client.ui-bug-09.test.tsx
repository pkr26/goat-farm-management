/**
 * ui-bug-09: the sidebar offers Photo screening only on a server that
 * screens photos. Before the fix every health.view holder saw the item on a
 * server with GOATFARM_SCREENING_ENABLED off, and every screening call there
 * answered 503 ("try again").
 */

import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { ALL_PERMISSIONS, capabilitiesHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { AppLayoutClient as AppLayout } from "./app-layout-client";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});

function healthFeedItems() {
  const group = screen.getByText("Health & Feed").closest('[data-slot="sidebar-group"]');
  expect(group).not.toBeNull();
  return within(group as HTMLElement)
    .getAllByRole("link")
    .map((link) => link.textContent);
}

describe("the Photo screening nav item (ui-bug-09)", () => {
  it("is left out on a server with Photo screening off", async () => {
    server.use(capabilitiesHandler({ screening: false }));
    renderWithProviders(<AppLayout defaultOpen={true}>{null}</AppLayout>);

    await waitFor(() => expect(healthFeedItems()).toEqual(["Health", "Feeding"]));
    expect(screen.queryByRole("link", { name: "Photo screening" })).not.toBeInTheDocument();
  });

  it("is offered on a server that screens photos", async () => {
    server.use(capabilitiesHandler({ screening: true }));
    renderWithProviders(<AppLayout defaultOpen={true}>{null}</AppLayout>);

    await waitFor(() =>
      expect(healthFeedItems()).toEqual(["Health", "Photo screening", "Feeding"]),
    );
  });

  it("stays out when the answer carries no capabilities (an older server)", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ is_owner: true, permissions: ALL_PERMISSIONS }),
      ),
    );
    renderWithProviders(<AppLayout defaultOpen={true}>{null}</AppLayout>);

    await waitFor(() => expect(healthFeedItems()).toEqual(["Health", "Feeding"]));
  });
});
