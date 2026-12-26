/**
 * security-11 (fe-session-transport-1, fe-auth-pages-shell-1): a farm-list
 * read that fails for a reason a retry can fix (no connection, a timeout, a
 * 5xx during a restart, 408, 429) right after a reload or a sign-in leaves the
 * person signed in with "farms unavailable" (farmsError). It used to run the
 * whole session teardown: other tabs read the removed goatfarm.farmId as a
 * sign-out and threw their forms away, the retry keys of money and stock
 * saves were wiped, the worker's offline duty list was deleted, and an
 * interactive sign-in also revoked the session it had just minted, so a
 * recovery code already spent on the server was wasted.
 *
 * The server's own refusals keep today's endings: an interactive sign-in is
 * revoked and fails; a reload forgets the session in this tab only (it never
 * revoked anything), and a session the server rejects is still ended for
 * every tab by the API client's auth-failure handler.
 */

import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { IDEMPOTENCY_SESSION_STORAGE_KEY } from "@/lib/idempotent-request";
import { TEST_USER, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

const { pushMock, replaceMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  replaceMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const FARM_KEY = "goatfarm.farmId";
const AUTH_EVENT_KEY = "goatfarm.authEvent";
const OFFLINE_SHIFT_KEY = "herdly:offline-shift:v1";
const TWO_FARMS = [
  { id: 1, name: "Farm One", location: null, timezone: "Asia/Kolkata", role: null },
  { id: 2, name: "Farm Two", location: null, timezone: "Asia/Kolkata", role: null },
];
const WORKER = { id: 9, email: "worker@goatfarm.test", name: "Worker" };
const ANOTHER = { id: 10, email: "another@goatfarm.test", name: "Another" };

/** Long enough for establishSession's two reads 750 ms apart. */
const SETTLE_TIMEOUT = { timeout: 5000 };

function Probe() {
  const auth = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(auth.loading)}</span>
      <span data-testid="user">{auth.user ? auth.user.email : "none"}</span>
      <span data-testid="farmId">{auth.farmId === null ? "none" : String(auth.farmId)}</span>
      <span data-testid="farms">{auth.farms.map((farm) => farm.id).join(",")}</span>
      <span data-testid="farmsError">{auth.farmsError ?? "none"}</span>
      <span data-testid="getFarmsError">{String(auth.getFarmsError?.())}</span>
      <button
        onClick={() =>
          void auth.signIn("worker-token", WORKER).then(
            () => { signInOutcome = "resolved"; },
            () => { signInOutcome = "rejected"; },
          )
        }
      >
        sign-in
      </button>
      <button
        onClick={() =>
          void auth.signIn("setup-token", ANOTHER, { sessionOnly: true }).then(
            () => { signInOutcome = "resolved"; },
            () => { signInOutcome = "rejected"; },
          )
        }
      >
        sign-in-setup
      </button>
      <button
        onClick={() =>
          void auth.signIn("another-token", ANOTHER).then(
            () => { signInOutcome = "resolved"; },
            () => { signInOutcome = "rejected"; },
          )
        }
      >
        sign-in-another
      </button>
      <button
        onClick={() =>
          void auth.refreshFarms().then(
            () => { refreshOutcome = "resolved"; },
            () => { refreshOutcome = "rejected"; },
          )
        }
      >
        refresh-farms
      </button>
      <button onClick={() => void auth.signOut()}>sign-out</button>
    </div>
  );
}

let signInOutcome: "pending" | "resolved" | "rejected" = "pending";
let refreshOutcome: "pending" | "resolved" | "rejected" = "pending";

/** Every logout the provider sends, by route. */
function countRevocations() {
  const calls = { cookie: 0, session: 0 };
  server.use(
    http.post("/api/auth/logout", () => {
      calls.cookie += 1;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/auth/logout-session", () => {
      calls.session += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return calls;
}

/** GET /api/auth/farms answers `failure` for the first `failures` reads and
 * the list after that. */
function farmsFailing(failures: number, failure: () => Response, list: readonly object[] = TWO_FARMS) {
  const state = { calls: 0 };
  server.use(
    http.get("/api/auth/farms", () => {
      state.calls += 1;
      return state.calls <= failures ? failure() : HttpResponse.json(list);
    }),
  );
  return state;
}

const unavailable = () => HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 });

/** The session state a reload must not destroy: the shared farm choice, one
 * live retry key of an ambiguous save, and the worker's offline shift. */
function seedDeviceState() {
  localStorage.setItem(FARM_KEY, "2");
  const record = JSON.stringify([
    {
      version: 1,
      digest: "a".repeat(64),
      key: "0f8fad5b-d9cb-469f-a165-70867728950e",
      expiresAt: Date.now() + 90_000,
    },
  ]);
  sessionStorage.setItem(IDEMPOTENCY_SESSION_STORAGE_KEY, record);
  const shift = JSON.stringify({ actorScope: "1", farmScope: "2", expiresAt: Date.now() + 3_600_000 });
  sessionStorage.setItem(OFFLINE_SHIFT_KEY, shift);
  return { record, shift };
}

function storageSpies() {
  const proto = Object.getPrototypeOf(window.localStorage) as Storage;
  return { removals: vi.spyOn(proto, "removeItem"), writes: vi.spyOn(proto, "setItem") };
}

function removedKeys(spy: ReturnType<typeof storageSpies>["removals"]): string[] {
  return spy.mock.calls.map(([key]) => String(key));
}

function wroteKey(spy: ReturnType<typeof storageSpies>["writes"], key: string): boolean {
  return spy.mock.calls.some(([written]) => written === key);
}

/** Captures what this tab tells the other tabs on the auth channel. */
function listenToOtherTabs() {
  const messages: unknown[] = [];
  const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("goatfarm.auth");
  if (channel) channel.onmessage = (event: MessageEvent) => messages.push(event.data);
  return { messages, close: () => channel?.close() };
}

async function expectLoaded() {
  await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"), SETTLE_TIMEOUT);
}

beforeEach(() => {
  pushMock.mockClear();
  replaceMock.mockClear();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.clear();
  sessionStorage.clear();
  signInOutcome = "pending";
  refreshOutcome = "pending";
});

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
});

describe("a reload whose farm list cannot be read (fe-session-transport-1)", () => {
  it("keeps the person signed in with farms unavailable, and touches nothing shared", async () => {
    const { record, shift } = seedDeviceState();
    const revocations = countRevocations();
    const farms = farmsFailing(2, unavailable);
    const spies = storageSpies();
    const otherTabs = listenToOtherTabs();
    try {
      renderWithProviders(<Probe />);
      await expectLoaded();

      expect(farms.calls).toBe(2);
      expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
      expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
      expect(screen.getByTestId("getFarmsError")).toHaveTextContent("unavailable");
      expect(screen.getByTestId("farmId")).toHaveTextContent("none");
      expect(screen.getByTestId("farms")).toBeEmptyDOMElement();
      // No farm is selected, so nothing farm-scoped can be sent by mistake.
      expect(currentRequestScope()).toBeNull();

      // The farm choice, the retry key and the offline shift all survive.
      expect(localStorage.getItem(FARM_KEY)).toBe("2");
      expect(sessionStorage.getItem(IDEMPOTENCY_SESSION_STORAGE_KEY)).toBe(record);
      expect(sessionStorage.getItem(OFFLINE_SHIFT_KEY)).toBe(shift);
      const removed = removedKeys(spies.removals);
      expect(removed).not.toContain(FARM_KEY);
      expect(removed).not.toContain(IDEMPOTENCY_SESSION_STORAGE_KEY);
      expect(removed).not.toContain(OFFLINE_SHIFT_KEY);

      // Nothing revoked, nothing told to the other tabs, no trip to /login.
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
      expect(revocations).toEqual({ cookie: 0, session: 0 });
      expect(wroteKey(spies.writes, AUTH_EVENT_KEY)).toBe(false);
      expect(otherTabs.messages).toEqual([]);
      expect(replaceMock).not.toHaveBeenCalledWith("/login");
    } finally {
      otherTabs.close();
    }
  });

  it("Retry reads the list again and returns to the farm this browser had chosen", async () => {
    seedDeviceState();
    countRevocations();
    farmsFailing(2, unavailable);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");

    await user.click(screen.getByRole("button", { name: "refresh-farms" }));

    await waitFor(() => expect(screen.getByTestId("farmId")).toHaveTextContent("2"));
    expect(screen.getByTestId("farms")).toHaveTextContent("1,2");
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(screen.getByTestId("getFarmsError")).toHaveTextContent("null");
    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(refreshOutcome).toBe("resolved");
    expect(currentRequestScope()?.farmScope).toBe("2");
  });

  it("a Retry that fails again keeps the session and the unavailable state", async () => {
    seedDeviceState();
    const revocations = countRevocations();
    farmsFailing(3, unavailable);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    await waitFor(() => expect(refreshOutcome).toBe("rejected"));

    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    expect(localStorage.getItem(FARM_KEY)).toBe("2");
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  });

  it.each([
    ["no connection", () => HttpResponse.error()],
    ["a 500", () => HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 })],
    ["a 502 page from the proxy", () => new HttpResponse("<html>Bad Gateway</html>", { status: 502, headers: { "Content-Type": "text/html" } })],
    ["a 408", () => HttpResponse.json({ detail: "Request Timeout" }, { status: 408 })],
    ["a 429 from the edge limit", () => HttpResponse.json({ detail: "Too Many Requests" }, { status: 429 })],
    ["a captive portal's page where JSON was due", () => new HttpResponse("<html>Wi-Fi login</html>", { status: 200, headers: { "Content-Type": "text/html" } })],
  ])("treats %s as farms unavailable", async (_label, failure) => {
    const { shift } = seedDeviceState();
    const revocations = countRevocations();
    farmsFailing(2, failure as () => Response);
    renderWithProviders(<Probe />);
    await expectLoaded();

    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    expect(localStorage.getItem(FARM_KEY)).toBe("2");
    expect(sessionStorage.getItem(OFFLINE_SHIFT_KEY)).toBe(shift);
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  });

  it("a refusal from the server forgets the session in this tab only", async () => {
    // 404: a tablet session whose farm is gone. The reload revoked nothing and
    // the cookie still works, so the other tabs, the farm choice, the retry
    // keys and the offline shift are not this tab's to destroy.
    const { record, shift } = seedDeviceState();
    const revocations = countRevocations();
    farmsFailing(2, () => HttpResponse.json({ detail: "Farm not found" }, { status: 404 }));
    const spies = storageSpies();
    const otherTabs = listenToOtherTabs();
    try {
      renderWithProviders(<Probe />);
      await expectLoaded();

      expect(screen.getByTestId("user")).toHaveTextContent("none");
      expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
      expect(currentRequestScope()).toBeNull();
      await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
      expect(revocations).toEqual({ cookie: 0, session: 0 });
      expect(localStorage.getItem(FARM_KEY)).toBe("2");
      expect(sessionStorage.getItem(IDEMPOTENCY_SESSION_STORAGE_KEY)).toBe(record);
      expect(sessionStorage.getItem(OFFLINE_SHIFT_KEY)).toBe(shift);
      expect(removedKeys(spies.removals)).not.toContain(FARM_KEY);
      expect(wroteKey(spies.writes, AUTH_EVENT_KEY)).toBe(false);
      expect(otherTabs.messages).toEqual([]);
    } finally {
      otherTabs.close();
    }
  });

  it("a session the server rejects is still ended for every tab by the auth-failure handler", async () => {
    let refreshes = 0;
    server.use(
      http.post("/api/auth/refresh", () => {
        refreshes += 1;
        return refreshes === 1
          ? HttpResponse.json({ access_token: "rotated-token", user: TEST_USER })
          : HttpResponse.json({ detail: "Session has been revoked" }, { status: 401 });
      }),
      http.get("/api/auth/farms", () => HttpResponse.json({ detail: "Session has been revoked" }, { status: 401 })),
    );
    const spies = storageSpies();
    renderWithProviders(<Probe />);
    await expectLoaded();

    expect(screen.getByTestId("user")).toHaveTextContent("none");
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
    // The rejected refresh is the server's verdict: the other tabs are told.
    expect(wroteKey(spies.writes, AUTH_EVENT_KEY)).toBe(true);
  });
});

describe("a sign-in whose farm list cannot be read (fe-auth-pages-shell-1)", () => {
  function startSignedOut() {
    server.use(http.post("/api/auth/refresh", () => new HttpResponse(null, { status: 401 })));
  }

  it("keeps the new session, revokes nothing and resolves, so a spent recovery code is not wasted", async () => {
    startSignedOut();
    localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    const farms = farmsFailing(2, unavailable);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    const spies = storageSpies();
    const otherTabs = listenToOtherTabs();
    try {
      await user.click(screen.getByRole("button", { name: "sign-in" }));
      await waitFor(() => expect(signInOutcome).toBe("resolved"), SETTLE_TIMEOUT);

      expect(farms.calls).toBe(2);
      expect(screen.getByTestId("user")).toHaveTextContent(WORKER.email);
      expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
      expect(screen.getByTestId("farmId")).toHaveTextContent("none");
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
      expect(revocations).toEqual({ cookie: 0, session: 0 });
      expect(localStorage.getItem(FARM_KEY)).toBe("2");
      expect(removedKeys(spies.removals)).not.toContain(FARM_KEY);
      expect(wroteKey(spies.writes, AUTH_EVENT_KEY)).toBe(false);
      expect(otherTabs.messages).toEqual([]);
    } finally {
      otherTabs.close();
    }
  });

  it("the cookie-free tablet setup keeps its session too: no bearer revocation", async () => {
    startSignedOut();
    const revocations = countRevocations();
    farmsFailing(2, () => HttpResponse.error());
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-in-setup" }));
    await waitFor(() => expect(signInOutcome).toBe("resolved"), SETTLE_TIMEOUT);

    expect(screen.getByTestId("user")).toHaveTextContent(ANOTHER.email);
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  });

  it("an authoritative refusal still revokes the new session and fails the sign-in", async () => {
    startSignedOut();
    const revocations = countRevocations();
    farmsFailing(2, () => HttpResponse.json({ detail: "Forbidden" }, { status: 403 }));
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(signInOutcome).toBe("rejected"), SETTLE_TIMEOUT);

    expect(screen.getByTestId("user")).toHaveTextContent("none");
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    await waitFor(() => expect(revocations.cookie).toBe(1));
  });

  it("a sign-in over a farm-selected session never keeps the previous farm", async () => {
    // Farm 1 is selected for the reloaded owner. A second account signs in in
    // this tab and its farm list fails: the old farm, its X-Farm-Id and its
    // cached data must not carry over to the new account.
    const { queryClient } = renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("farmId")).toHaveTextContent("1");
    queryClient.setQueryData(["previous-account-row"], { stale: true });
    const revocations = countRevocations();
    farmsFailing(2, unavailable);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "sign-in-another" }));
    await waitFor(() => expect(signInOutcome).toBe("resolved"), SETTLE_TIMEOUT);

    expect(screen.getByTestId("user")).toHaveTextContent(ANOTHER.email);
    expect(screen.getByTestId("farmId")).toHaveTextContent("none");
    expect(screen.getByTestId("farms")).toBeEmptyDOMElement();
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    expect(currentRequestScope()).toBeNull();
    expect(queryClient.getQueryData(["previous-account-row"])).toBeUndefined();
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  });

  it("a later good sign-in, and a sign-out, clear the unavailable state", async () => {
    startSignedOut();
    countRevocations();
    farmsFailing(2, unavailable, [TWO_FARMS[0]]);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable"), SETTLE_TIMEOUT);

    signInOutcome = "pending";
    await user.click(screen.getByRole("button", { name: "sign-in-another" }));
    await waitFor(() => expect(signInOutcome).toBe("resolved"));
    expect(screen.getByTestId("user")).toHaveTextContent(ANOTHER.email);
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(screen.getByTestId("farmId")).toHaveTextContent("1");

    farmsFailing(2, unavailable);
    signInOutcome = "pending";
    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable"), SETTLE_TIMEOUT);

    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(screen.getByTestId("getFarmsError")).toHaveTextContent("null");
  });
});
