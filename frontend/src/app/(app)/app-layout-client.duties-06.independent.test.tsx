/**
 * duties-06, independent tester (round 1): Logout from the manager app on a
 * pinned shed tablet (product-ux-gaps-2).
 *
 * The implementer's tests stop at "router.replace('/worker/login') was
 * called". These follow the navigation inside one signed-in session (one
 * AuthProvider, as in the app) and check what the next worker meets:
 * - the PIN pad of the pinned farm, not the one-time setup screen and never
 *   the email form, and nothing redirects onwards to /login afterwards;
 * - with no signal, the sign-out stays durable (security-07): the pending
 *   revocation marker is kept and the PIN pad says sign-out will finish;
 * - the tablet's pin is never written or removed by a Logout (security-02);
 * - site data that refuses to be read sends Logout to /login and still
 *   signs out;
 * - the Telugu shell's Logout does the same.
 */

import { IDBFactory } from "fake-indexeddb";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSyncExternalStore } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import WorkerLoginPage from "@/app/worker/login/page";
import { WorkerShell } from "@/app/worker/layout";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { clearWorkerOutboxBackoff } from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import { AppLayoutClient as AppLayout } from "./app-layout-client";

/** A router whose replace() moves the app to that page (as Next does). */
const nav = vi.hoisted(() => {
  let pathname = "/kidding";
  const listeners = new Set<() => void>();
  return {
    replaced: [] as string[],
    pushed: [] as string[],
    get pathname() {
      return pathname;
    },
    set(next: string) {
      pathname = next;
      for (const listener of listeners) listener();
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: (href: string) => {
      nav.pushed.push(href);
    },
    replace: (href: string) => {
      nav.replaced.push(href);
      nav.set(href.split(/[?#]/, 1)[0] ?? href);
    },
    prefetch: vi.fn(),
  }),
  usePathname: () =>
    useSyncExternalStore(
      nav.subscribe,
      () => nav.pathname,
      () => nav.pathname,
    ),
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
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const PIN_KEY = "herdly.tabletFarm";
const MARKER = "herdly.pendingRevocation.v1";

let logoutCalls: (string | null)[];
let logoutAnswer: () => Response;
let rosterFarms: (string | null)[];

beforeEach(() => {
  nav.set("/kidding");
  nav.replaced.length = 0;
  nav.pushed.length = 0;
  setAccessToken(null);
  setCurrentFarmId(null);
  vi.stubGlobal("indexedDB", new IDBFactory());
  clearWorkerOutboxBackoff();
  logoutCalls = [];
  rosterFarms = [];
  logoutAnswer = () => new HttpResponse(null, { status: 204 }) as Response;
  server.use(
    http.post("/api/auth/logout", ({ request }) => {
      logoutCalls.push(request.headers.get("Authorization"));
      return logoutAnswer();
    }),
    http.get("/api/auth/worker-roster", ({ request }) => {
      rosterFarms.push(new URL(request.url).searchParams.get("farm_id"));
      return HttpResponse.json({
        items: [{ membership_id: 21, display_name: "Ravi" }],
        next_after_membership_id: null,
      });
    }),
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** The class of the storage the app reads (window.localStorage). On a host
 * whose own localStorage shadows jsdom's, the test setup installs an
 * in-memory one whose class is not the global Storage: a spy on
 * Storage.prototype would watch nothing there. */
function storageProto(): Storage {
  return Object.getPrototypeOf(window.localStorage) as Storage;
}

/** The page the router is on: the manager app's /kidding (where a tablet duty
 * left the vet), the PIN pad, or the email sign-in page. */
function CurrentPage() {
  const pathname = useSyncExternalStore(
    nav.subscribe,
    () => nav.pathname,
    () => nav.pathname,
  );
  if (pathname === "/worker/login") {
    return (
      <WorkerShell>
        <WorkerLoginPage />
      </WorkerShell>
    );
  }
  if (pathname === "/login") return <p data-testid="email-sign-in">email sign-in</p>;
  return (
    <AppLayout defaultOpen={true}>
      <p>kidding page</p>
    </AppLayout>
  );
}

async function renderTablet(language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    language === "te" ? (
      <LanguageProvider>
        <CurrentPage />
      </LanguageProvider>
    ) : (
      <CurrentPage />
    ),
    createTestQueryClient(),
  );
  await screen.findByText("Test Goat Farm");
  return user;
}

describe("duties-06 (independent): Logout on a pinned shed tablet", () => {
  it("lands on the pinned farm's PIN pad, not the setup screen, and goes nowhere else", async () => {
    window.localStorage.setItem(PIN_KEY, "1");
    const user = await renderTablet();

    await user.click(screen.getByRole("button", { name: "Logout" }));

    expect(await screen.findByTestId("worker-roster")).toHaveTextContent("Ravi");
    expect(rosterFarms).toContain("1");
    expect(
      screen.queryByRole("heading", { name: translate("en", "worker.setup.title") }),
    ).not.toBeInTheDocument();
    await waitFor(() => expect(logoutCalls).toHaveLength(1));
    await waitFor(() => expect(window.localStorage.getItem(MARKER)).toBeNull());
    await settle(100);
    expect(nav.replaced).toEqual(["/worker/login"]);
    expect(screen.queryByTestId("email-sign-in")).not.toBeInTheDocument();
    expect(window.localStorage.getItem(PIN_KEY)).toBe("1");
  });

  it("keeps the sign-out durable with no signal: the marker stays and the PIN pad says so", async () => {
    window.localStorage.setItem(PIN_KEY, "1");
    logoutAnswer = () => HttpResponse.error() as Response;
    const user = await renderTablet();

    await user.click(screen.getByRole("button", { name: "Logout" }));

    await waitFor(() => expect(logoutCalls.length).toBeGreaterThanOrEqual(1));
    expect(await screen.findByTestId("worker-pending-revocation")).toBeInTheDocument();
    expect(window.localStorage.getItem(MARKER)).not.toBeNull();
    expect(await screen.findByTestId("worker-roster")).toBeInTheDocument();
    await settle(100);
    expect(nav.replaced).toEqual(["/worker/login"]);
    expect(window.localStorage.getItem(PIN_KEY)).toBe("1");
  });

  it("never writes or removes the tablet's pin", async () => {
    window.localStorage.setItem(PIN_KEY, "1");
    const user = await renderTablet();
    const proto = storageProto();
    const writes = vi.spyOn(proto, "setItem");
    const removals = vi.spyOn(proto, "removeItem");
    const clears = vi.spyOn(proto, "clear");

    await user.click(screen.getByRole("button", { name: "Logout" }));
    await screen.findByTestId("worker-roster");
    await settle(100);

    // The spies are live: the sign-out wrote its pending-revocation marker
    // and removed it (and the session's farm) once the server answered.
    expect(writes.mock.calls.some(([key]) => key === MARKER)).toBe(true);
    expect(removals.mock.calls.some(([key]) => key === MARKER)).toBe(true);
    expect(removals.mock.calls.some(([key]) => key === "goatfarm.farmId")).toBe(true);
    expect(writes.mock.calls.filter(([key]) => key === PIN_KEY)).toEqual([]);
    expect(removals.mock.calls.filter(([key]) => key === PIN_KEY)).toEqual([]);
    expect(clears).not.toHaveBeenCalled();
    expect(window.localStorage.getItem(PIN_KEY)).toBe("1");
  });

  it("goes to the email sign-in page, and still signs out, when the pin cannot be read", async () => {
    window.localStorage.setItem(PIN_KEY, "1");
    const user = await renderTablet();
    const proto = storageProto();
    const read = proto.getItem;
    vi.spyOn(proto, "getItem").mockImplementation(function (this: Storage, key: string) {
      if (key === PIN_KEY) throw new Error("site data blocked");
      return read.call(this, key);
    });

    await user.click(screen.getByRole("button", { name: "Logout" }));

    await waitFor(() => expect(nav.replaced).toEqual(["/login"]));
    expect(await screen.findByTestId("email-sign-in")).toBeInTheDocument();
    await waitFor(() => expect(logoutCalls).toHaveLength(1));
  });

  it("does the same from the Telugu shell", async () => {
    window.localStorage.setItem(PIN_KEY, "1");
    const user = await renderTablet("te");

    await user.click(screen.getByRole("button", { name: translate("te", "common.logout") }));

    expect(await screen.findByTestId("worker-roster")).toBeInTheDocument();
    await settle(100);
    expect(nav.replaced).toEqual(["/worker/login"]);
    expect(window.localStorage.getItem(PIN_KEY)).toBe("1");
  });

  it("keeps the email sign-in page for a pin naming a farm id of zero", async () => {
    window.localStorage.setItem(PIN_KEY, "0");
    const user = await renderTablet();
    await user.click(screen.getByRole("button", { name: "Logout" }));
    await waitFor(() => expect(nav.replaced).toEqual(["/login"]));
    expect(await screen.findByTestId("email-sign-in")).toBeInTheDocument();
  });
});
