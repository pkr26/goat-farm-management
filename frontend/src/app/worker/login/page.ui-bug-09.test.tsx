/**
 * ui-bug-09: the shared tablet when this server has tablet sign-in off, and
 * when nobody has a PIN yet.
 *
 * Before the fix "Set up this tablet" pinned the farm on a server whose
 * roster answered 404, the pinned tablet then said "Something went wrong /
 * Check your connection" (which no retry fixes), and an empty roster reused
 * "No farm on this tablet". Now the setup stops before pinning, a pinned
 * tablet says sign-in is off on this server, and an empty roster says nobody
 * has a tablet PIN yet.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { capabilitiesHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerLoginPage from "./page";

const { replaceMock, signOutMock } = vi.hoisted(() => ({
  replaceMock: vi.fn(),
  signOutMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/worker/login",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  // warning: setup's "not enrolled" notice (security-02). The mocked useAuth
  // here says farm 3 while the real provider selects farm 1, so the
  // enrolment answer names another farm and the page warns.
  toast: { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() },
}));

const signIn = vi.fn();

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn,
    signOut: signOutMock,
    user: { id: 1, email: "owner@farm.in", name: "Owner", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: () => [],
  }),
}));

const ROSTER_DISABLED = { detail: "Worker roster is disabled.", code: "FEATURE_DISABLED" };

beforeEach(() => {
  window.localStorage.clear();
  setAccessToken("manager-token", 1);
  setCurrentFarmId("3");
  replaceMock.mockClear();
  signOutMock.mockClear();
  signIn.mockReset();
  server.use(
    http.post("/api/auth/login", () =>
      HttpResponse.json({
        access_token: "manager-token",
        token_type: "bearer",
        user: { id: 1, email: "owner@farm.in", name: "Owner", must_change_password: false },
      }),
    ),
  );
});

function renderLogin() {
  return renderWithProviders(
    <LanguageProvider>
      <WorkerLoginPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function signInForSetup() {
  const user = userEvent.setup();
  renderLogin();
  await user.click(await screen.findByTestId("worker-setup-start"));
  await user.type(screen.getByLabelText(/^(Email|ఇమెయిల్)$/), "owner@farm.in");
  await user.type(screen.getByLabelText(/^(Password|పాస్‌వర్డ్)$/), "owner-pass-123");
  await user.click(screen.getByRole("button", { name: /^(Continue|కొనసాగించు)$/ }));
  return user;
}

describe("Set up this tablet on a server with tablet sign-in off", () => {
  it.each(["en", "te"] as const)(
    "refuses before pinning: no farm to pick, nothing written, Cancel signs out (%s)",
    async (language) => {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
      server.use(capabilitiesHandler({ worker_roster: false }));
      const user = await signInForSetup();

      const refusal = await screen.findByTestId("worker-setup-roster-disabled");
      expect(refusal).toHaveTextContent(translate(language, "worker.roster.disabled"));
      expect(screen.queryByTestId("setup-farm-3")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();
      expect(window.localStorage.getItem("herdly.tabletFarm")).toBeNull();

      await user.click(screen.getByRole("button", { name: translate(language, "common.cancel") }));
      await waitFor(() => expect(signOutMock).toHaveBeenCalled());
      expect(window.localStorage.getItem("herdly.tabletFarm")).toBeNull();
    },
  );

  it("still offers the farms when the server has tablet sign-in on", async () => {
    server.use(capabilitiesHandler({ worker_roster: true }));
    const user = await signInForSetup();
    await user.click(await screen.findByTestId("setup-farm-3"));
    await waitFor(() => expect(window.localStorage.getItem("herdly.tabletFarm")).toBe("3"));
    expect(screen.queryByTestId("worker-setup-roster-disabled")).not.toBeInTheDocument();
  });
});

describe("A pinned tablet", () => {
  beforeEach(() => {
    window.localStorage.setItem("herdly.tabletFarm", "3");
  });

  it.each(["en", "te"] as const)(
    "says tablet sign-in is off when the roster answers FEATURE_DISABLED, never 'try again' (%s)",
    async (language) => {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
      server.use(
        http.get("/api/auth/worker-roster", () =>
          HttpResponse.json(ROSTER_DISABLED, { status: 404 }),
        ),
      );
      renderLogin();

      const disabled = await screen.findByTestId("worker-roster-disabled");
      expect(disabled).toHaveTextContent(translate(language, "worker.roster.disabled"));
      expect(
        screen.queryByText(translate(language, "common.somethingWentWrong")),
      ).not.toBeInTheDocument();
      expect(screen.queryByText(translate(language, "worker.login.loadFailed"))).not.toBeInTheDocument();
      expect(
        screen.queryByRole("button", { name: translate(language, "worker.login.retry") }),
      ).not.toBeInTheDocument();
    },
  );

  it("keeps the connection message for any other failed roster read", async () => {
    server.use(
      http.get("/api/auth/worker-roster", () =>
        HttpResponse.json({ detail: "Not Found" }, { status: 404 }),
      ),
    );
    renderLogin();

    expect(await screen.findByText("Could not load the worker list. Check your connection.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster-disabled")).not.toBeInTheDocument();
  });

  it.each(["en", "te"] as const)(
    "gives an empty roster its own words, not 'no farm on this tablet' (%s)",
    async (language) => {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
      server.use(
        http.get("/api/auth/worker-roster", () =>
          HttpResponse.json({ items: [], next_after_membership_id: null }),
        ),
      );
      renderLogin();

      const empty = await screen.findByTestId("worker-roster-empty");
      const words = translate(language, "worker.roster.empty");
      expect(empty).toHaveTextContent(words);
      expect(words).not.toBe(translate(language, "worker.needFarm.title"));
      expect(screen.queryByText(translate(language, "worker.needFarm.title"))).not.toBeInTheDocument();
      expect(screen.queryByText(translate(language, "worker.login.loadFailed"))).not.toBeInTheDocument();
    },
  );
});
