/**
 * security-11: the farm picker when the signed-in person's farm list could
 * not be read (no connection, a timeout, a 5xx while the server restarts, 408
 * or 429). It says so, offers Retry and Sign out, and never shows the
 * "No farms yet — create your first one" state: an owner who reads that would
 * create a second copy of a farm they already have.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FarmSelectPage from "./page";

const { pushMock, replaceMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  replaceMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/farm-select",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TWO_FARMS = [
  { id: 1, name: "Test Goat Farm", location: "Solapur", timezone: "Asia/Kolkata", role: null },
  { id: 2, name: "Second Farm", location: null, timezone: "Asia/Kolkata", role: "Mover" },
];

/** The reload's two farm-list reads fail; later reads answer `after`. */
function farmsUnavailableOnLoad(extraFailures = 0, after: readonly object[] = TWO_FARMS) {
  const state = { calls: 0 };
  server.use(
    http.get("/api/auth/farms", () => {
      state.calls += 1;
      return state.calls <= 2 + extraFailures
        ? HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 })
        : HttpResponse.json(after);
    }),
  );
  return state;
}

function countLogouts() {
  const calls = { count: 0 };
  server.use(
    http.post("/api/auth/logout", () => {
      calls.count += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return calls;
}

async function findPanel(): Promise<HTMLElement> {
  return await screen.findByTestId("farms-unavailable", {}, { timeout: 5000 });
}

beforeEach(() => {
  pushMock.mockClear();
  replaceMock.mockClear();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.clear();
});

afterEach(() => {
  localStorage.clear();
});

describe("FarmSelectPage when the farm list could not be read (security-11)", () => {
  it("says the farms could not load, offers Retry and Sign out, and never invites creating a farm", async () => {
    farmsUnavailableOnLoad();
    const logouts = countLogouts();
    renderWithProviders(<FarmSelectPage />);

    const panel = await findPanel();
    expect(within(panel).getByRole("alert")).toHaveTextContent("Couldn't load your farms");
    expect(within(panel).getByRole("alert")).toHaveTextContent(
      "You are still signed in. This does not mean you have no farms: check the connection and tap Retry.",
    );
    expect(within(panel).getByRole("button", { name: "Retry" })).toBeEnabled();
    expect(within(panel).getByTestId("farms-unavailable-sign-out")).toBeEnabled();
    expect(screen.queryByText("No farms yet — create your first one below.")).not.toBeInTheDocument();
    expect(screen.queryByText("Create a farm")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/farm name/i)).not.toBeInTheDocument();
    expect(logouts.count).toBe(0);
    expect(replaceMock).not.toHaveBeenCalledWith("/login");
  });

  it("Retry loads the list and marks the farm this browser had chosen", async () => {
    localStorage.setItem("goatfarm.farmId", "2");
    farmsUnavailableOnLoad();
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Second Farm")).toBeInTheDocument();
    expect(screen.getByText("Test Goat Farm")).toBeInTheDocument();
    expect(screen.queryByTestId("farms-unavailable")).not.toBeInTheDocument();
    const current = screen.getByText("Second Farm").closest("button");
    expect(current).not.toBeNull();
    expect(within(current as HTMLElement).getByText("current")).toBeInTheDocument();
    // Creating a farm is offered again once the real list is on screen.
    expect(screen.getByText("Create a farm")).toBeInTheDocument();
  });

  it("a Retry that fails again keeps the panel, with Retry enabled for the next try", async () => {
    farmsUnavailableOnLoad(1);
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    await waitFor(() =>
      expect(within(screen.getByTestId("farms-unavailable")).getByRole("button", { name: "Retry" })).toBeEnabled(),
    );
    expect(screen.queryByText("Create a farm")).not.toBeInTheDocument();

    await user.click(within(screen.getByTestId("farms-unavailable")).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Second Farm")).toBeInTheDocument();
  });

  it("a genuinely empty list after Retry shows the create-farm state", async () => {
    farmsUnavailableOnLoad(0, []);
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("No farms yet — create your first one below.")).toBeInTheDocument();
    expect(screen.queryByTestId("farms-unavailable")).not.toBeInTheDocument();
  });

  it("Sign out from the panel revokes the session and goes to /login", async () => {
    farmsUnavailableOnLoad();
    const logouts = countLogouts();
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();

    await user.click(within(panel).getByTestId("farms-unavailable-sign-out"));

    await waitFor(() => expect(logouts.count).toBe(1));
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
  });

  it("is in Telugu on a Telugu screen", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    farmsUnavailableOnLoad();
    renderWithProviders(
      <LanguageProvider>
        <FarmSelectPage />
      </LanguageProvider>,
    );

    const panel = await findPanel();
    const alert = within(panel).getByRole("alert");
    expect(alert).toHaveTextContent(te["farmSelect.loadFailed.title"]!);
    expect(alert).toHaveTextContent(te["farmSelect.loadFailed.description"]!);
    expect(within(panel).getByRole("button", { name: te["common.retry"]! })).toBeInTheDocument();
    expect(within(panel).getByTestId("farms-unavailable-sign-out")).toHaveTextContent(te["farmSelect.signOut"]!);
    expect(screen.queryByText("Couldn't load your farms")).not.toBeInTheDocument();
  });
});
