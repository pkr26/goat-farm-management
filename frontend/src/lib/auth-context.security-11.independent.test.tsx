/**
 * security-11, independent verification (fe-session-transport-1,
 * fe-auth-pages-shell-1). Written without the implementer's reasoning, aimed
 * at what its own tests leave out:
 *
 * - a faithful two-tab check: everything a tab writes to the shared
 *   localStorage and the auth BroadcastChannel while its farm list fails is
 *   replayed into a second, healthy tab, which must stay signed in on its
 *   farm (and a control proves the same replay does sign that tab out after
 *   a real sign-out);
 * - the teardown calls themselves (endOfflineShift, the outbox backoff) and
 *   a real offline shift in IndexedDB, not only its sessionStorage marker;
 * - mixed answers (a 503, then the server's refusal), a request deadline
 *   (TimeoutError) and an AbortError;
 * - a sibling tab's sign-out and farm switch reaching a tab whose farms are
 *   unavailable, a revoke tombstone surviving, a rejected session during
 *   Retry, the cookie-free tablet setup refused, and the synchronous reads a
 *   sign-in continuation makes.
 */

import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { IDEMPOTENCY_SESSION_STORAGE_KEY } from "@/lib/idempotent-request";
import { endOfflineShift, readOfflineShift } from "@/lib/worker-offline-shift";
import { clearWorkerOutboxBackoff, writeWorkerSnapshot } from "@/lib/worker-outbox";
import { TEST_USER, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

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

// The teardown steps the plan names, observed as calls (the real
// implementations still run).
vi.mock("@/lib/worker-offline-shift", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/worker-offline-shift")>();
  return { ...actual, endOfflineShift: vi.fn(actual.endOfflineShift) };
});
vi.mock("@/lib/worker-outbox", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/worker-outbox")>();
  return { ...actual, clearWorkerOutboxBackoff: vi.fn(actual.clearWorkerOutboxBackoff) };
});

const FARM_KEY = "goatfarm.farmId";
const AUTH_EVENT_KEY = "goatfarm.authEvent";
const OFFLINE_SHIFT_KEY = "herdly:offline-shift:v1";
const AUTH_CHANNEL = "goatfarm.auth";
const TWO_FARMS = [
  { id: 1, name: "Farm One", location: null, timezone: "Asia/Kolkata", role: null },
  { id: 2, name: "Farm Two", location: null, timezone: "Asia/Kolkata", role: null },
];
const OWNER = { id: 5, email: "owner5@goatfarm.test", name: "Owner Five" };
/** Two reads 750 ms apart, plus the bootstrap, on a loaded runner. */
const LONG = 15_000;
const SETTLE = { timeout: 5000 };

type Outcome = "pending" | "resolved" | "rejected";
let signInOutcome: Outcome = "pending";
let refreshOutcome: Outcome = "pending";
/** What a sign-in continuation reads synchronously right after signIn. */
let continuationRead: { farms: number[]; farmsError: string | null } | null = null;

function Probe() {
  const auth = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(auth.loading)}</span>
      <span data-testid="user">{auth.user ? auth.user.email : "none"}</span>
      <span data-testid="farmId">{auth.farmId === null ? "none" : String(auth.farmId)}</span>
      <span data-testid="farms">{auth.farms.map((farm) => farm.id).join(",")}</span>
      <span data-testid="farmsError">{auth.farmsError ?? "none"}</span>
      <button
        onClick={() => {
          void auth.signIn("owner5-token", OWNER).then(
            () => {
              signInOutcome = "resolved";
              continuationRead = {
                farms: auth.getFarms().map((farm) => farm.id),
                farmsError: auth.getFarmsError(),
              };
            },
            () => { signInOutcome = "rejected"; },
          );
        }}
      >
        sign-in
      </button>
      <button
        onClick={() =>
          void auth.signIn("setup5-token", OWNER, { sessionOnly: true }).then(
            () => { signInOutcome = "resolved"; },
            () => { signInOutcome = "rejected"; },
          )
        }
      >
        sign-in-setup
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

/** GET /api/auth/farms answers each listed response in turn, then `rest`. */
function farmsAnswering(sequence: Array<() => Response>, rest: () => Response = () => HttpResponse.json(TWO_FARMS)) {
  const state = { calls: 0 };
  server.use(
    http.get("/api/auth/farms", () => {
      const answer = sequence[state.calls] ?? rest;
      state.calls += 1;
      return answer();
    }),
  );
  return state;
}

const unavailable = () => HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 });
const forbidden = () => HttpResponse.json({ detail: "Forbidden" }, { status: 403 });
const notFound = () => HttpResponse.json({ detail: "Farm not found" }, { status: 404 });

function signedOutAtLaunch() {
  server.use(http.post("/api/auth/refresh", () => new HttpResponse(null, { status: 401 })));
}

async function expectLoaded() {
  await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"), SETTLE);
}

/** A real offline shift for worker 9 on farm 2: the IndexedDB snapshot the
 * offline page reads and the sessionStorage marker that names it. */
async function seedOfflineShift(): Promise<void> {
  const now = Date.now();
  const expiresAt = now + 3_600_000;
  await writeWorkerSnapshot("9:2", {
    version: 1, actorScope: "9", farmScope: "2", workerName: "Ravi", farmName: "Farm Two",
    verifiedAt: now, expiresAt,
    tasks: [{ id: 41, title: "Clean the kidding pen", dueDate: "2026-12-17", canComplete: true, canSkip: true }],
  });
  sessionStorage.setItem(OFFLINE_SHIFT_KEY, JSON.stringify({ actorScope: "9", farmScope: "2", expiresAt }));
}

/** One live retry key of an ambiguous money or stock save. */
function seedRetryKey(): string {
  const record = JSON.stringify([
    { version: 1, digest: "b".repeat(64), key: "1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b", expiresAt: Date.now() + 90_000 },
  ]);
  sessionStorage.setItem(IDEMPOTENCY_SESSION_STORAGE_KEY, record);
  return record;
}

type SiblingSignal =
  | { kind: "storage"; key: string; oldValue: string | null; newValue: string | null }
  | { kind: "channel"; data: unknown };

/** Everything this tab shows the other open tabs: each CHANGE to the shared
 * localStorage (a browser fires a storage event in every other tab for a
 * change, never for rewriting the same value or removing an absent key) and
 * each message on the auth BroadcastChannel. */
function recordSiblingSignals() {
  const signals: SiblingSignal[] = [];
  const proto = Object.getPrototypeOf(window.localStorage) as Storage;
  const realSet = proto.setItem;
  const realRemove = proto.removeItem;
  vi.spyOn(proto, "setItem").mockImplementation(function recordSet(this: Storage, key: string, value: string) {
    const before = this.getItem(key);
    realSet.call(this, key, value);
    if (this === window.localStorage && before !== String(value)) {
      signals.push({ kind: "storage", key: String(key), oldValue: before, newValue: String(value) });
    }
  });
  vi.spyOn(proto, "removeItem").mockImplementation(function recordRemove(this: Storage, key: string) {
    const before = this.getItem(key);
    realRemove.call(this, key);
    if (this === window.localStorage && before !== null) {
      signals.push({ kind: "storage", key: String(key), oldValue: before, newValue: null });
    }
  });
  const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(AUTH_CHANNEL);
  if (channel) channel.onmessage = (event: MessageEvent) => signals.push({ kind: "channel", data: event.data });
  return {
    signals,
    /** Stop recording. Channel messages arrive a few tasks later, so wait
     * well past that before deciding nothing was posted. */
    stop: async () => {
      await act(async () => { await settle(150); });
      channel?.close();
      vi.restoreAllMocks();
    },
  };
}

/** Deliver a recorded tab's signals to the tab rendered now, as a browser
 * would: the shared storage changes, then the storage event fires here. */
async function deliverToThisTab(signals: readonly SiblingSignal[]) {
  const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(AUTH_CHANNEL);
  try {
    await act(async () => {
      for (const signal of signals) {
        if (signal.kind === "storage") {
          if (signal.newValue === null) window.localStorage.removeItem(signal.key);
          else window.localStorage.setItem(signal.key, signal.newValue);
          // No storageArea: the receiving listener reads key and newValue
          // only, and the test realm's storage shim is not jsdom's Storage.
          window.dispatchEvent(new StorageEvent("storage", {
            key: signal.key, oldValue: signal.oldValue, newValue: signal.newValue,
          }));
        } else {
          channel?.postMessage(signal.data);
        }
      }
      await settle(50);
    });
  } finally {
    channel?.close();
  }
}

/** Tab A: a healthy dashboard tab on farm 2, rendered after tab B finished. */
async function renderHealthySiblingOnFarmTwo() {
  window.localStorage.setItem(FARM_KEY, "2");
  setAccessToken(null);
  setCurrentFarmId(null);
  server.resetHandlers();
  replaceMock.mockClear();
  server.use(http.get("/api/auth/farms", () => HttpResponse.json(TWO_FARMS)));
  const tab = renderWithProviders(<Probe />);
  await expectLoaded();
  expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
  expect(screen.getByTestId("farmId")).toHaveTextContent("2");
  return tab;
}

beforeEach(() => {
  pushMock.mockClear();
  replaceMock.mockClear();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.mocked(endOfflineShift).mockClear();
  vi.mocked(clearWorkerOutboxBackoff).mockClear();
  signInOutcome = "pending";
  refreshOutcome = "pending";
  continuationRead = null;
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

describe("a second, healthy tab while this tab's farm list fails (fe-session-transport-1)", () => {
  it("control: the replay does sign the healthy tab out after this tab really signs out", async () => {
    // Proves the two-tab replay below can see a sign-out: without this, an
    // empty recording would pass for the wrong reason.
    window.localStorage.setItem(FARM_KEY, "2");
    countRevocations();
    server.use(http.get("/api/auth/farms", () => HttpResponse.json(TWO_FARMS)));
    const user = userEvent.setup();
    const tabB = renderWithProviders(<Probe />);
    await expectLoaded();
    const recording = recordSiblingSignals();
    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    await waitFor(() => expect(recording.signals.some((signal) => signal.kind === "channel")).toBe(true));
    await recording.stop();
    tabB.unmount();
    expect(recording.signals.some((signal) => signal.kind === "storage" && signal.key === FARM_KEY && signal.newValue === null)).toBe(true);
    // The recorder hears this realm's auth channel too, so an empty channel
    // recording below means nothing was posted.
    expect(typeof BroadcastChannel).toBe("function");
    expect(recording.signals.some((signal) => signal.kind === "channel")).toBe(true);

    await renderHealthySiblingOnFarmTwo();
    await deliverToThisTab(recording.signals);

    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    expect(replaceMock).toHaveBeenCalledWith("/login");
  }, LONG);

  it("a reload whose two farm reads fail (503) leaves the healthy tab signed in on its farm", async () => {
    window.localStorage.setItem(FARM_KEY, "2");
    countRevocations();
    farmsAnswering([unavailable, unavailable]);
    const recording = recordSiblingSignals();
    const tabB = renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    await recording.stop();
    tabB.unmount();
    // Nothing tab A acts on: no farm-key change, no sign-out event, no message.
    expect(recording.signals.filter((signal) => signal.kind === "channel")).toEqual([]);
    expect(recording.signals.filter((signal) => signal.kind === "storage" && (signal.key === FARM_KEY || signal.key === AUTH_EVENT_KEY))).toEqual([]);

    await renderHealthySiblingOnFarmTwo();
    await deliverToThisTab(recording.signals);

    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(screen.getByTestId("farmId")).toHaveTextContent("2");
    expect(currentRequestScope()?.farmScope).toBe("2");
    expect(replaceMock).not.toHaveBeenCalledWith("/login");
  }, LONG);

  it("a sign-in in this tab whose farm list fails (no connection) leaves the healthy tab alone", async () => {
    signedOutAtLaunch();
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    farmsAnswering([() => HttpResponse.error(), () => HttpResponse.error()]);
    const user = userEvent.setup();
    const tabB = renderWithProviders(<Probe />);
    await expectLoaded();
    const recording = recordSiblingSignals();
    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(signInOutcome).toBe("resolved"), SETTLE);
    await recording.stop();
    tabB.unmount();
    expect(revocations).toEqual({ cookie: 0, session: 0 });
    expect(recording.signals.filter((signal) => signal.kind === "channel")).toEqual([]);

    await renderHealthySiblingOnFarmTwo();
    await deliverToThisTab(recording.signals);

    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(screen.getByTestId("farmId")).toHaveTextContent("2");
    expect(replaceMock).not.toHaveBeenCalledWith("/login");
  }, LONG);

  it("a reload the server refuses (404) forgets the session in this tab only: the healthy tab stays", async () => {
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    farmsAnswering([notFound, notFound]);
    const recording = recordSiblingSignals();
    const tabB = renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("user")).toHaveTextContent("none");
    await recording.stop();
    tabB.unmount();
    expect(revocations).toEqual({ cookie: 0, session: 0 });

    await renderHealthySiblingOnFarmTwo();
    await deliverToThisTab(recording.signals);

    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(screen.getByTestId("farmId")).toHaveTextContent("2");
    expect(replaceMock).not.toHaveBeenCalledWith("/login");
  }, LONG);
});

describe("nothing shared is torn down by a transient farm-list failure", () => {
  it("a reload keeps the offline shift in IndexedDB, the retry key and the farm choice; no teardown runs", async () => {
    await seedOfflineShift();
    const record = seedRetryKey();
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    farmsAnswering([unavailable, unavailable]);
    renderWithProviders(<Probe />);
    await expectLoaded();

    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    expect(vi.mocked(endOfflineShift)).not.toHaveBeenCalled();
    expect(vi.mocked(clearWorkerOutboxBackoff)).not.toHaveBeenCalled();
    const shift = await readOfflineShift();
    expect(shift?.tasks.map((task) => task.title)).toEqual(["Clean the kidding pen"]);
    expect(sessionStorage.getItem(IDEMPOTENCY_SESSION_STORAGE_KEY)).toBe(record);
    expect(window.localStorage.getItem(FARM_KEY)).toBe("2");
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  }, LONG);

  it("an interactive sign-in keeps them too, and resolves with the farms unavailable", async () => {
    signedOutAtLaunch();
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    farmsAnswering([unavailable, unavailable]);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    // Seeded after the signed-out launch: a launch whose refresh the server
    // rejects ends the offline shift by design (unchanged by security-11).
    await seedOfflineShift();
    const record = seedRetryKey();
    vi.mocked(endOfflineShift).mockClear();
    vi.mocked(clearWorkerOutboxBackoff).mockClear();

    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(signInOutcome).toBe("resolved"), SETTLE);

    expect(screen.getByTestId("user")).toHaveTextContent(OWNER.email);
    expect(screen.getByTestId("loading")).toHaveTextContent("false");
    expect(vi.mocked(endOfflineShift)).not.toHaveBeenCalled();
    expect(vi.mocked(clearWorkerOutboxBackoff)).not.toHaveBeenCalled();
    expect((await readOfflineShift())?.workerName).toBe("Ravi");
    expect(sessionStorage.getItem(IDEMPOTENCY_SESSION_STORAGE_KEY)).toBe(record);
    expect(window.localStorage.getItem(FARM_KEY)).toBe("2");
    await settle(50);
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  }, LONG);

  it("the continuation right after signIn reads no farms and 'unavailable' synchronously", async () => {
    // The login page decides where to go from getFarms() the moment signIn
    // resolves; the tablet's manager link reads getFarmsError() the same way.
    signedOutAtLaunch();
    countRevocations();
    farmsAnswering([unavailable, unavailable]);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(signInOutcome).toBe("resolved"), SETTLE);

    expect(continuationRead).toEqual({ farms: [], farmsError: "unavailable" });
  }, LONG);

  it("a real sign-out from the unavailable state still tears everything down and tells the other tabs", async () => {
    await seedOfflineShift();
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    farmsAnswering([unavailable, unavailable]);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    const recording = recordSiblingSignals();

    await user.click(screen.getByRole("button", { name: "sign-out" }));

    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    await waitFor(() => expect(revocations.cookie).toBe(1));
    await recording.stop();
    expect(vi.mocked(endOfflineShift)).toHaveBeenCalled();
    expect(vi.mocked(clearWorkerOutboxBackoff)).toHaveBeenCalled();
    expect(window.localStorage.getItem(FARM_KEY)).toBeNull();
    expect(recording.signals.some((signal) => signal.kind === "storage" && signal.key === AUTH_EVENT_KEY)).toBe(true);
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(replaceMock).toHaveBeenCalledWith("/login");
  }, LONG);
});

describe("which failures are transient", () => {
  /** fetch rejects for the farm list only; everything else goes to MSW. */
  function farmListRejectsWith(error: unknown) {
    const realFetch = globalThis.fetch;
    const calls = { farms: 0 };
    vi.spyOn(globalThis, "fetch").mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (new URL(url, "http://localhost").pathname === "/api/auth/farms") {
        calls.farms += 1;
        return Promise.reject(error);
      }
      return realFetch(input, init);
    });
    return calls;
  }

  it.each([
    ["the request's own deadline (TimeoutError)", () => new DOMException("The operation timed out.", "TimeoutError")],
    ["an abort without its reason (AbortError)", () => new DOMException("The operation was aborted.", "AbortError")],
  ])("%s keeps a reloaded session with the farms unavailable", async (_label, makeError) => {
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    const calls = farmListRejectsWith(makeError());
    renderWithProviders(<Probe />);
    await expectLoaded();

    expect(calls.farms).toBe(2);
    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    expect(window.localStorage.getItem(FARM_KEY)).toBe("2");
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  }, LONG);

  it.each([
    ["a 504 from the proxy", () => new HttpResponse("<html>Gateway Timeout</html>", { status: 504, headers: { "Content-Type": "text/html" } })],
    ["a 503 with Retry-After", () => HttpResponse.json({ detail: "Busy" }, { status: 503, headers: { "Retry-After": "30" } })],
    ["a 429 with Retry-After from the shared /api/auth limit", () => HttpResponse.json({ detail: "Too Many Requests" }, { status: 429, headers: { "Retry-After": "2" } })],
  ])("%s at sign-in keeps the new session: nothing revoked", async (_label, failure) => {
    signedOutAtLaunch();
    const revocations = countRevocations();
    farmsAnswering([failure, failure]);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(signInOutcome).toBe("resolved"), SETTLE);

    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    await settle(50);
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  }, LONG);

  it("a 503 then the server's refusal (403) at sign-in is a refusal: revoked, and the sign-in fails", async () => {
    signedOutAtLaunch();
    const revocations = countRevocations();
    farmsAnswering([unavailable, forbidden]);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-in" }));
    await waitFor(() => expect(signInOutcome).toBe("rejected"), SETTLE);

    expect(screen.getByTestId("user")).toHaveTextContent("none");
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    await waitFor(() => expect(revocations.cookie).toBe(1));
  }, LONG);

  it("a 503 then a 404 on a reload forgets the session in this tab only, touching nothing shared", async () => {
    await seedOfflineShift();
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    farmsAnswering([unavailable, notFound]);
    renderWithProviders(<Probe />);
    await expectLoaded();

    expect(screen.getByTestId("user")).toHaveTextContent("none");
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(vi.mocked(endOfflineShift)).not.toHaveBeenCalled();
    expect(vi.mocked(clearWorkerOutboxBackoff)).not.toHaveBeenCalled();
    expect((await readOfflineShift())?.workerName).toBe("Ravi");
    expect(window.localStorage.getItem(FARM_KEY)).toBe("2");
    expect(revocations).toEqual({ cookie: 0, session: 0 });
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
  }, LONG);

  it("the cookie-free tablet setup refused (403) revokes only its own bearer, never the cookie", async () => {
    signedOutAtLaunch();
    const revocations = countRevocations();
    farmsAnswering([forbidden, forbidden]);
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-in-setup" }));
    await waitFor(() => expect(signInOutcome).toBe("rejected"), SETTLE);

    await waitFor(() => expect(revocations.session).toBe(1));
    expect(revocations.cookie).toBe(0);
    expect(screen.getByTestId("user")).toHaveTextContent("none");
  }, LONG);
});

describe("other tabs and later answers reach a tab whose farms are unavailable", () => {
  async function reloadWithFarmsUnavailable() {
    farmsAnswering([unavailable, unavailable]);
    const view = renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");
    return view;
  }

  it("a sibling tab's sign-out (the farm key removed) signs this tab out too", async () => {
    window.localStorage.setItem(FARM_KEY, "2");
    countRevocations();
    await reloadWithFarmsUnavailable();

    await deliverToThisTab([{ kind: "storage", key: FARM_KEY, oldValue: "2", newValue: null }]);

    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(replaceMock).toHaveBeenCalledWith("/login");
  }, LONG);

  it("a sibling tab's sign-out on the auth channel signs this tab out too", async () => {
    countRevocations();
    await reloadWithFarmsUnavailable();

    await deliverToThisTab([{ kind: "channel", data: "logout:1765929600000:1:sibling" }]);

    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
  }, LONG);

  it("a sibling tab's farm switch changes nothing now, and Retry opens that newer choice", async () => {
    window.localStorage.setItem(FARM_KEY, "2");
    countRevocations();
    await reloadWithFarmsUnavailable();

    await deliverToThisTab([{ kind: "storage", key: FARM_KEY, oldValue: "2", newValue: "1" }]);
    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(screen.getByTestId("farmId")).toHaveTextContent("none");
    expect(screen.getByTestId("farmsError")).toHaveTextContent("unavailable");

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    await waitFor(() => expect(screen.getByTestId("farmId")).toHaveTextContent("1"));
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
  }, LONG);

  it("a revoke tombstone survives the failure, and Retry still makes the choice explicit", async () => {
    // Another tab learned farm 2 was revoked: every tab must choose again,
    // never auto-land on the first farm of the list.
    window.localStorage.setItem(FARM_KEY, "revoked:2");
    countRevocations();
    await reloadWithFarmsUnavailable();
    expect(window.localStorage.getItem(FARM_KEY)).toBe("revoked:2");

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    await waitFor(() => expect(refreshOutcome).toBe("resolved"));

    expect(screen.getByTestId("farms")).toHaveTextContent("1,2");
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(screen.getByTestId("farmId")).toHaveTextContent("none");
    expect(currentRequestScope()).toBeNull();
  }, LONG);

  it("a session the server rejects during Retry is ended in every tab", async () => {
    countRevocations();
    await reloadWithFarmsUnavailable();
    server.use(
      http.get("/api/auth/farms", () => HttpResponse.json({ detail: "Session has been revoked" }, { status: 401 })),
      http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "Session has been revoked" }, { status: 401 })),
    );
    const recording = recordSiblingSignals();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "refresh-farms" }));

    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    await recording.stop();
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(recording.signals.some((signal) => signal.kind === "storage" && signal.key === AUTH_EVENT_KEY)).toBe(true);
    expect(replaceMock).toHaveBeenCalledWith("/login");
  }, LONG);

  it("two overlapping Retries settle on one farm list and keep the one session", async () => {
    window.localStorage.setItem(FARM_KEY, "2");
    const revocations = countRevocations();
    await reloadWithFarmsUnavailable();
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const reads = { count: 0 };
    server.use(
      http.get("/api/auth/farms", async () => {
        reads.count += 1;
        await gate;
        return HttpResponse.json(TWO_FARMS);
      }),
    );
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    release();

    await waitFor(() => expect(screen.getByTestId("farmId")).toHaveTextContent("2"));
    expect(screen.getByTestId("farmsError")).toHaveTextContent("none");
    expect(screen.getByTestId("user")).toHaveTextContent(TEST_USER.email);
    expect(revocations).toEqual({ cookie: 0, session: 0 });
  }, LONG);
});
