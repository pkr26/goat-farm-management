/**
 * frontend-01 independent verification (round 1): the tablet set-up and PIN
 * sign-in copy a Telugu worker or manager reads on /worker/login.
 *
 * The set-up button said 'ఈ టాబ్లెట్‌ను సెటప్ చేయం' ('we won't set up this
 * tablet'), the negative of the action it starts; the sign-in prompt mixed the
 * Latin 'PIN' into Telugu. Both are rendered here from the real page.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerLoginPage from "./page";

const { router } = vi.hoisted(() => ({ router: { replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() } }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/worker/login",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  setAccessToken(null);
  setCurrentFarmId(null);
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({
        items: [{ membership_id: 11, display_name: "Alice" }],
        next_after_membership_id: null,
      }),
    ),
  );
});

afterEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderLogin() {
  const client = createTestQueryClient();
  const view = renderWithProviders(
    <LanguageProvider>
      <WorkerLoginPage />
    </LanguageProvider>,
    client,
  );
  await view.waitForAuthIdle();
  return view;
}

describe("worker login copy in Telugu (frontend-01)", () => {
  it("asks the manager to set up the tablet, in the imperative", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    await renderLogin();

    const start = await screen.findByTestId("worker-setup-start");
    expect(start).toHaveTextContent("ఈ టాబ్లెట్‌ను సెటప్ చేయండి");
    expect(start.textContent ?? "").not.toMatch(/సెటప్ చేయం(?!డ)/);
    expect(screen.getByText("ఈ టాబ్లెట్‌లో ఫారం లేదు")).toBeInTheDocument();

    await userEvent.setup().click(start);
    const credentials = await screen.findByTestId("worker-setup-credentials");
    expect(within(credentials).getByRole("heading", { level: 1 })).toHaveTextContent(
      "ఈ టాబ్లెట్‌ను సెటప్ చేయండి",
    );
    const description = within(credentials).getByText(/ఒక్కసారి మాత్రమే/);
    expect(description).toHaveTextContent("పిన్‌తోనే");
    expect(description.textContent ?? "").not.toMatch(/\bPIN\b/);
    expect(credentials.textContent ?? "").not.toMatch(/ట్యాబ్లెట్/);
  });

  it("asks a worker for the PIN in Telugu script on the roster", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    localStorage.setItem("herdly.tabletFarm", "3");
    await renderLogin();

    expect(await screen.findByRole("button", { name: "Alice" })).toBeVisible();
    expect(screen.getByText("మీ పేరు నొక్కండి, తర్వాత పిన్ నమోదు చేయండి.")).toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toMatch(/\bPIN\b|ట్యాబ్లెట్/);
  });

  it("keeps the English set-up copy unchanged", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    await renderLogin();

    expect(await screen.findByTestId("worker-setup-start")).toHaveTextContent("Set up this tablet");
  });
});
