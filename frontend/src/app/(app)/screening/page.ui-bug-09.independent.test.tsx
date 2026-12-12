/**
 * ui-bug-09, independent tests (tester): /screening on a server with Photo
 * screening off.
 *
 * What the implementer's tests leave out: a slow permissions answer (nothing
 * may be asked of the screening API before or after it), a deep link that
 * names a photo and a filter, an older server whose answer carries no
 * capabilities, a failed permissions read (that is not "switched off"), and
 * a caller without health.view.
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { ALL_PERMISSIONS, capabilitiesHandler, server, TEST_CAPABILITIES } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import ScreeningPage from "./page";

const { search } = vi.hoisted(() => ({ search: { value: "" } }));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/screening",
  useSearchParams: () => new URLSearchParams(search.value),
  useParams: () => ({}),
}));

let screeningCalls: string[];

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

beforeEach(() => {
  search.value = "";
  screeningCalls = [];
  server.use(
    http.all("/api/screening/*", ({ request }) => {
      screeningCalls.push(`${request.method} ${new URL(request.url).pathname}`);
      return HttpResponse.json({ detail: "Screening is not enabled" }, { status: 503 });
    }),
  );
});

function renderPage(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <ScreeningPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 50));
}

describe("/screening on a server with Photo screening off (ui-bug-09)", () => {
  it("asks nothing of the screening API while the answer is slow, nor after it", async () => {
    const answer = deferred();
    server.use(
      http.get("/api/auth/permissions", async () => {
        await answer.promise;
        return HttpResponse.json({
          is_owner: true,
          permissions: ALL_PERMISSIONS,
          capabilities: { ...TEST_CAPABILITIES, screening: false },
        });
      }),
    );
    renderPage();
    await settle();
    expect(screen.queryByTestId("screening-not-available")).toBeNull();
    expect(screeningCalls).toEqual([]);

    answer.resolve();
    expect(await screen.findByTestId("screening-not-available")).toHaveTextContent(
      "Photo screening is not set up on this server.",
    );
    await settle();
    expect(screeningCalls).toEqual([]);
  });

  it("does not open a photo named in a deep link", async () => {
    search.value = "image_id=2&status=FLAGGED&offset=25";
    server.use(capabilitiesHandler({ screening: false }));
    renderPage("te");

    expect(await screen.findByTestId("screening-not-available")).toHaveTextContent(
      translate("te", "screening.notAvailable"),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    await settle();
    expect(screeningCalls).toEqual([]);
  });

  it("treats an older server's answer without capabilities as not set up here", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ is_owner: true, permissions: ALL_PERMISSIONS }),
      ),
    );
    renderPage();
    expect(await screen.findByTestId("screening-not-available")).toBeInTheDocument();
    await settle();
    expect(screeningCalls).toEqual([]);
  });

  it("says the permissions read failed, not that the feature is off, when the read fails", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ detail: "Unavailable" }, { status: 503 }),
      ),
    );
    renderPage();
    expect(await screen.findByText(translate("en", "permissionsError.loadFailed"))).toBeInTheDocument();
    expect(screen.queryByTestId("screening-not-available")).toBeNull();
    expect(screeningCalls).toEqual([]);
  });

  it("tells a caller without health.view about access, on either kind of server", async () => {
    server.use(
      capabilitiesHandler(
        { screening: false },
        ALL_PERMISSIONS.filter((code) => !code.startsWith("health.")),
        false,
      ),
    );
    renderPage();
    expect(await screen.findByText(translate("en", "common.noAccess"))).toBeInTheDocument();
    expect(screen.queryByTestId("screening-not-available")).toBeNull();
    await settle();
    expect(screeningCalls).toEqual([]);
  });

  it("mounts the review page once the server says it screens photos", async () => {
    server.use(capabilitiesHandler({ screening: true }));
    renderPage();
    await waitFor(() => expect(screeningCalls.length).toBeGreaterThan(0));
    expect(screen.queryByTestId("screening-not-available")).toBeNull();
  });
});
