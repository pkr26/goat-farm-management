/**
 * ui-bug-09, independent tests (tester): the sidebar's Photo screening item
 * follows the server's capabilities.
 *
 * What the implementer's tests leave out: the Telugu sidebar, a non-owner
 * role that reads health (a vet) on both kinds of server, a malformed answer
 * (a string where a boolean belongs), and the rest of the sidebar staying
 * exactly as it was.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { ALL_PERMISSIONS, capabilitiesHandler, server, TEST_CAPABILITIES } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { AppLayoutClient as AppLayout } from "./app-layout-client";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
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

const VET_PERMISSIONS = ["health.view", "health.manage", "tasks.view", "tasks.complete", "animals.view"];

function navLinks(): string[] {
  return screen.getAllByRole("link").map((link) => link.getAttribute("href") ?? "");
}

function renderShell(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <AppLayout defaultOpen={true}>{null}</AppLayout>
    </LanguageProvider>,
  );
}

describe("the Photo screening nav item (ui-bug-09, independent)", () => {
  it("is left out of the Telugu sidebar on a server without it, and the rest stays", async () => {
    server.use(capabilitiesHandler({ screening: false }));
    renderShell("te");
    const health = await screen.findByRole("link", { name: translate("te", "nav.health") });
    expect(health).toHaveAttribute("href", "/health");
    expect(screen.queryByRole("link", { name: translate("te", "nav.screening") })).toBeNull();
    expect(navLinks()).not.toContain("/screening");
    for (const href of ["/dashboard", "/animals", "/feeding", "/tasks", "/team", "/finance"]) {
      expect(navLinks()).toContain(href);
    }
  });

  it("is in the Telugu sidebar on a server that screens photos", async () => {
    server.use(capabilitiesHandler({ screening: true }));
    renderShell("te");
    expect(
      await screen.findByRole("link", { name: translate("te", "nav.screening") }),
    ).toHaveAttribute("href", "/screening");
  });

  it.each([
    [false, false],
    [true, true],
  ] as const)(
    "follows the server for a vet who reads health (screening %s)",
    async (screening, offered) => {
      server.use(capabilitiesHandler({ screening }, VET_PERMISSIONS, false));
      renderShell();
      await screen.findByRole("link", { name: "Health" });
      await waitFor(() => expect(navLinks().includes("/screening")).toBe(offered));
      // Neither answer widens what the vet sees elsewhere.
      expect(navLinks()).not.toContain("/finance");
      expect(navLinks()).not.toContain("/team");
    },
  );

  it("stays out on a malformed answer (a string where a boolean belongs)", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({
          is_owner: true,
          permissions: ALL_PERMISSIONS,
          capabilities: { ...TEST_CAPABILITIES, screening: "true" },
        }),
      ),
    );
    renderShell();
    await screen.findByRole("link", { name: "Health" });
    expect(navLinks()).not.toContain("/screening");
  });
});
