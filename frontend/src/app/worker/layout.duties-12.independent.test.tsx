/**
 * duties-12 (independent tester): the worker shell registers the tablet's service
 * worker as /sw.js?build=<build id> on every worker page (the PIN pad and the
 * saved-shift page included, signed in or not), names the same build the served
 * page names in its herdly-build meta tag, and fetches this build's Telugu catalog
 * through the tablet's worker whatever language the tablet shows.
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import {
  createServiceWorkerHost,
  deploymentServer,
  ORIGIN as SW_ORIGIN,
  pageBuild,
  type ServiceWorkerHost,
} from "@/test/service-worker-host";
import { settle } from "@/test/settle";

import { WorkerShell } from "./layout";

const { authState, navState, swRegistration, swRegisterMock, catalogLoadMock, toastErrorMock } = vi.hoisted(() => ({
  authState: {
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker" } as { id: number; email: string; name: string | null } | null,
    farmId: 3 as number | null,
    loading: false,
  },
  navState: { pathname: "/worker" },
  swRegistration: { update: vi.fn<() => Promise<void>>(() => Promise.resolve()) },
  swRegisterMock: vi.fn(),
  catalogLoadMock: vi.fn<(language: "en" | "te") => Promise<void>>(),
  toastErrorMock: vi.fn(),
}));

// The shell's catalog warm-up is observed; the language provider keeps its own loader.
vi.mock("@/lib/i18n", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/i18n")>();
  catalogLoadMock.mockImplementation(original.loadLanguageCatalog);
  return { ...original, loadLanguageCatalog: catalogLoadMock };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(() => Promise.resolve()),
    user: authState.user,
    farmId: authState.farmId,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: authState.loading,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: () => [],
  }),
}));

vi.mock("@/lib/worker-outbox", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  startWorkerOutbox: vi.fn(() => vi.fn()),
  readWorkerOutbox: vi.fn(async () => []),
}));

vi.mock("@/lib/toast", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/toast")>();
  return { ...original, toast: { ...original.toast, error: toastErrorMock } };
});

// The root layout is imported only for the build its metadata publishes.
vi.mock("next/font/google", () => {
  const loader = (family: string) => (options: { variable?: string }) => ({
    className: `__className_${family}`,
    variable: `__variable_${String(options.variable)}`,
    style: { fontFamily: family },
  });
  return {
    Inter: loader("Inter"),
    Fraunces: loader("Fraunces"),
    JetBrains_Mono: loader("JetBrains_Mono"),
    Noto_Sans_Telugu: loader("Noto_Sans_Telugu"),
  };
});
vi.mock("next/headers", () => ({
  headers: async () => new Headers(),
  cookies: async () => ({ get: () => undefined }),
}));

function useBareContainer(extra: Record<string, unknown> = {}) {
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { register: swRegisterMock, ...extra },
  });
}

beforeAll(() => {
  swRegisterMock.mockResolvedValue(swRegistration);
});

beforeEach(() => {
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
  );
  authState.user = { id: 7, email: "pin@farm.in", name: "Pin Worker" };
  authState.farmId = 3;
  authState.loading = false;
  navState.pathname = "/worker";
  swRegistration.update.mockClear();
  swRegisterMock.mockClear();
  // Each test states what the catalog fetch does; none leaks into the next.
  catalogLoadMock.mockReset().mockResolvedValue(undefined);
  toastErrorMock.mockClear();
  window.localStorage.clear();
  useBareContainer();
});

afterEach(() => {
  vi.unstubAllEnvs();
  useBareContainer();
});

function renderShell() {
  return renderWithProviders(<WorkerShell><p>worker page body</p></WorkerShell>, createTestQueryClient());
}

describe("duties-12 independent: every worker page registers this build's worker", () => {
  it.each([
    ["the PIN pad, signed out", "/worker/login", false, false],
    ["the saved-shift page, signed out", "/worker/offline", false, false],
    ["the PIN pad while a manager is signed in for setup", "/worker/login", true, false],
    ["the board while the session is still loading", "/worker", true, true],
  ])("%s registers /sw.js?build=<id> once, at the root scope, and checks for an update", async (_label, pathname, signedIn, loading) => {
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", "7b1e0c52-2f8d-4c1e-9a55-0d3f6e9b2a10");
    navState.pathname = pathname;
    authState.user = signedIn ? { id: 7, email: "pin@farm.in", name: "Pin Worker" } : null;
    authState.loading = loading;
    renderShell();
    await waitFor(() => expect(swRegistration.update).toHaveBeenCalled());
    // One argument: no scope or updateViaCache override, so the worker keeps
    // controlling "/" (the /worker pages and the /_next/static chunks).
    expect(swRegisterMock.mock.calls).toEqual([["/sw.js?build=7b1e0c52-2f8d-4c1e-9a55-0d3f6e9b2a10"]]);
  });

  it("a client-side move between worker pages keeps the one registration of this page load", async () => {
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", "build-one");
    const view = renderShell();
    await screen.findByTestId("end-shift");
    navState.pathname = "/worker/login";
    authState.user = null;
    view.rerender(<WorkerShell><p>worker page body</p></WorkerShell>);
    await screen.findByText("worker page body");
    await settle();
    expect(swRegisterMock).toHaveBeenCalledTimes(1);
  });

  it("a browser without service workers runs the pages with no registration and no catalog warm-up", async () => {
    Reflect.deleteProperty(navigator, "serviceWorker");
    expect("serviceWorker" in navigator).toBe(false);
    renderShell();
    await screen.findByTestId("end-shift");
    await settle();
    expect(swRegisterMock).not.toHaveBeenCalled();
    expect(catalogLoadMock).not.toHaveBeenCalled();
  });

  it.each([
    ["a production build id", "0f4c8a2e-6d1b-4b7a-93c5-2e8f1a7d6c40"],
    ["an id with URL-reserved characters", "release 2026/12?x=1&y"],
    ["no compiled id", undefined],
  ])("the build the registration names is the build the served page's meta tag names (%s)", async (_label, buildId) => {
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", buildId);
    vi.resetModules();
    const { metadata } = await import("@/app/layout");
    const served = (metadata.other as Record<string, string>)["herdly-build"];
    renderShell();
    await waitFor(() => expect(swRegisterMock).toHaveBeenCalledTimes(1));
    const registered = new URL(String(swRegisterMock.mock.calls[0][0]), SW_ORIGIN);
    expect(registered.pathname).toBe("/sw.js");
    expect([...registered.searchParams.keys()]).toEqual(["build"]);
    expect(registered.searchParams.get("build")).toBe(served);
  });
});

describe("duties-12 independent: the shell's Telugu catalog warm-up", () => {
  it("runs once per page load on a page the tablet's worker serves, in Telugu as in English, and never asks for English", async () => {
    useBareContainer({ controller: {} });
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const first = renderShell();
    await screen.findByTestId("end-shift");
    await settle();
    first.unmount();
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderShell();
    await screen.findByTestId("end-shift");
    await settle();
    expect(catalogLoadMock.mock.calls).toEqual([["te"], ["te"]]);
  });

  it("a warm-up that cannot reach the network stays silent: no error toast, no language change, the page keeps working", async () => {
    useBareContainer({ controller: {} });
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    catalogLoadMock.mockRejectedValueOnce(new TypeError("Failed to fetch dynamically imported module"));
    renderShell();
    await screen.findByTestId("end-shift");
    await settle();
    expect(catalogLoadMock).toHaveBeenCalledWith("te");
    expect(toastErrorMock).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("worker page body")).toBeInTheDocument();
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("en");
  });
});

/**
 * The shell against the browser model: an English tablet (the manager chose English)
 * never loads Telugu for itself, yet after every deployment that changes the Telugu
 * text each offline worker page can still switch to Telugu with no signal.
 */
describe("duties-12 independent: an English tablet across deployments", () => {
  it("each build's Telugu catalog is cached through the tablet's worker, so the offline pages can switch to Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    const site = deploymentServer("one");
    const host: ServiceWorkerHost = createServiceWorkerHost({ fetchImpl: site.fetch });
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: host.container });
    let pageBuildId = "one";
    // In the browser the catalog is a dynamic import: a request for this build's
    // Telugu chunk from a page the tablet's worker controls.
    catalogLoadMock.mockImplementation(async (language) => {
      if (language !== "te") return;
      const response = await host.request(`/_next/static/te-${pageBuildId}.js`);
      if (!response.ok) throw new Error("Telugu catalog unavailable");
    });
    const openShellPage = async (build: string) => {
      pageBuildId = build;
      vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", build);
      const page = renderShell();
      await screen.findByTestId("end-shift");
      await host.idle();
      page.unmount();
    };
    // Set-up day: the first page installs the worker; the next one is served by it.
    await openShellPage("one");
    await openShellPage("one");
    for (const build of ["two", "three"]) {
      site.deploy(build);
      // The board opens with signal and is answered by the new build.
      expect(pageBuild(await (await host.navigate("/worker")).text())).toBe(build);
      await host.idle();
      await openShellPage(build);
    }
    expect(host.activeScriptUrl()).toBe(`${SW_ORIGIN}/sw.js?build=three`);
    site.setOnline(false);
    for (const path of ["/worker", "/worker/login", "/worker/offline"]) {
      expect(pageBuild(await (await host.navigate(path)).text())).toBe("three");
      const telugu = await host.request("/_next/static/te-three.js").then((response) => response.ok, () => false);
      expect(telugu).toBe(true);
    }
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("en");
  });
});
