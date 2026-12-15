/**
 * ui-bug-09: a direct visit to /screening on a server with Photo screening
 * off. Before the fix the page mounted the queue, the provider scoreboard,
 * Disease check and Export dataset, and every one of them answered 503 as
 * "try again", which no retry can fix. Now the page says the feature is not
 * set up on this server and sends no screening request at all.
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { capabilitiesHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import ScreeningPage from "./page";

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/screening",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

let screeningCalls: string[];

beforeEach(() => {
  screeningCalls = [];
  server.use(
    http.get("/api/screening/*", ({ request }) => {
      screeningCalls.push(new URL(request.url).pathname);
      return HttpResponse.json({ detail: "Screening is not enabled" }, { status: 503 });
    }),
  );
});

function renderPage(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <ScreeningPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

describe("/screening on a server without Photo screening (ui-bug-09)", () => {
  it.each(["en", "te"] as const)(
    "says it is not set up here and offers nothing that can only fail (%s)",
    async (language) => {
      server.use(capabilitiesHandler({ screening: false }));
      renderPage(language);

      const state = await screen.findByTestId("screening-not-available");
      expect(state).toHaveTextContent(translate(language, "screening.notAvailable"));
      expect(
        screen.getByRole("heading", { level: 1, name: translate(language, "screening.title") }),
      ).toBeInTheDocument();
      for (const key of ["screening.check.button", "screening.export.button"] as const) {
        expect(screen.queryByRole("button", { name: translate(language, key) })).toBeNull();
      }
      expect(screen.queryByText(translate(language, "screening.stats.title"))).toBeNull();
      expect(screen.queryByText(translate(language, "common.somethingWentWrong"))).toBeNull();
      // Nothing was asked of the screening API.
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(screeningCalls).toEqual([]);
    },
  );

  it("keeps the review page on a server that screens photos", async () => {
    server.use(capabilitiesHandler({ screening: true }));
    renderPage("en");

    expect(await screen.findByRole("button", { name: "Disease check" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export dataset" })).toBeInTheDocument();
    expect(screen.queryByTestId("screening-not-available")).toBeNull();
    await waitFor(() => expect(screeningCalls.length).toBeGreaterThan(0));
  });
});
