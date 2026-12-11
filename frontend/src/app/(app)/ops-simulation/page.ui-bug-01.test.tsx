/**
 * ui-bug-01 (F10): UI decisions 2 and 3 took Plan (simulation.view) and Money
 * (finance.view) off the Farm Manager preset, so a Manager who opens
 * /ops-simulation directly (an old bookmark) lands on the no-access state, in English
 * and in Telugu, and the page never asks the server for the farm's plans,
 * scenarios, simulations or books.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { FARM_MANAGER_PRESET } from "@/test/fixtures/farm-manager-preset";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import OpsSimulationPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/ops-simulation",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** Refuse (and record) every Plan or Money request the page might make. */
function recordPlanAndMoneyRequests(): string[] {
  const calls: string[] = [];
  const refuse = ({ request }: { request: Request }) => {
    calls.push(`${request.method} ${new URL(request.url).pathname}`);
    return HttpResponse.json({ detail: "Missing permission: simulation.view" }, { status: 403 });
  };
  server.use(
    permissionsHandler([...FARM_MANAGER_PRESET]),
    http.all("/api/planner/*", refuse),
    http.all("/api/simulation/*", refuse),
    http.all("/api/ops-sim/*", refuse),
    http.all("/api/finance", refuse),
    http.all("/api/finance/*", refuse),
  );
  return calls;
}

describe("/ops-simulation — the Farm Manager preset (ui-bug-01)", () => {
  it("shows no access and never asks for the farm's plans or books", async () => {
    const calls = recordPlanAndMoneyRequests();
    const { waitForAuthIdle } = renderWithProviders(<OpsSimulationPage />);
    await waitForAuthIdle();
    expect(await screen.findByText("You don't have access to this page.")).toBeInTheDocument();
    await waitFor(() => expect(calls).toEqual([]));
  });

  it("says so in Telugu on a Telugu screen", async () => {
    const calls = recordPlanAndMoneyRequests();
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const { waitForAuthIdle } = renderWithProviders(
      <LanguageProvider>
        <OpsSimulationPage />
      </LanguageProvider>,
    );
    await waitForAuthIdle();
    expect(await screen.findByText(/మీకు ఈ పేజీ(కి)? యాక్సెస్ లేదు\./)).toBeInTheDocument();
    expect(screen.queryByText("You don't have access to this page.")).not.toBeInTheDocument();
    await waitFor(() => expect(calls).toEqual([]));
  });
});
