/**
 * ui-bug-02 independent verification (round 1): the PIN pad's roster on a
 * pinned tablet (UI-069). A roster that failed to load must read as a
 * failure with the tablet's large Retry, never as the empty roster ("no
 * workers on this tablet"), in English and in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerLoginPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker/login",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

let rosterReads = 0;

beforeEach(() => {
  rosterReads = 0;
  sessionStorage.clear();
  localStorage.clear();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.setItem("herdly.tabletFarm", "3");
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })),
  );
});

afterEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  document.documentElement.lang = "en";
});

function serveRoster(failures: number) {
  server.use(
    http.get("/api/auth/worker-roster", () => {
      rosterReads += 1;
      return rosterReads <= failures
        ? HttpResponse.json({ detail: "roster unavailable" }, { status: 503 })
        : HttpResponse.json({ items: [{ membership_id: 11, display_name: "Lakshmi" }], next_after_membership_id: null });
    }),
  );
}

async function renderLogin() {
  const view = renderWithProviders(
    <LanguageProvider>
      <WorkerLoginPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  return view;
}

describe("worker roster load failure (ui-bug-02 independent)", () => {
  it("is an error with a large Retry that brings the roster back", async () => {
    serveRoster(1);
    await renderLogin();

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    // Re-baselined for security-02 (UI-047): a 5xx with no saved names says
    // what happened instead of the generic "Something went wrong / Check your
    // connection"; it is still an error with the tablet's large Retry.
    expect(alert).toHaveTextContent("No signal — names will load when the tablet is back online.");
    expect(alert).not.toHaveTextContent("Something went wrong");
    // Not the empty-roster state, and not its fingerprint icon.
    expect(alert.querySelector("svg.lucide-fingerprint")).toBeNull();
    expect(screen.queryByTestId("worker-roster")).not.toBeInTheDocument();

    const retry = within(alert).getByRole("button", { name: "Retry" });
    expect(retry.className.split(/\s+/)).toContain("h-14");
    await userEvent.setup().click(retry);
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(document.querySelector('[data-tone="error"]')).toBeNull();
  });

  it("speaks Telugu on the Telugu-first tablet", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    serveRoster(5);
    await renderLogin();

    await waitFor(() => expect(document.querySelector('[data-tone="error"]')).not.toBeNull());
    const alert = screen.getByRole("alert");
    // Re-baselined for security-02 (UI-047): the 5xx's own Telugu words.
    expect(alert).toHaveTextContent("సిగ్నల్ లేదు — టాబ్లెట్‌కు సిగ్నల్ వచ్చాక పేర్లు వస్తాయి.");
    expect(alert).not.toHaveTextContent("ఏదో తప్పు జరిగింది.");
    expect(within(alert).getByRole("button", { name: "మళ్లీ ప్రయత్నించు" })).toBeInTheDocument();
  });
});
