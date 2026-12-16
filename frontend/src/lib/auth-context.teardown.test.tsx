/**
 * Behavioural coverage for the two AuthProvider teardown paths that reach
 * OUTSIDE React state: clearSession (sign-out / forced logout) and
 * applyFarmList's "no memberships left" branch. Both have to reset the two
 * module-level singletons the rest of the app reads without a hook — the api
 * client's X-Farm-Id scope and format.ts's active farm timezone — and
 * signOut's returned promise has to stay pending until the server-side
 * revocation actually settles, so a failed revocation stays retryable.
 */

import { IDBFactory } from "fake-indexeddb";
import { useQuery } from "@tanstack/react-query";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { farmToday } from "@/lib/format";
import { OFFLINE_QUEUE_STORAGE_KEY } from "@/lib/offline-queue";
import {
  clearWorkerOutboxBackoff,
  drainWorkerOutbox,
  persistWorkerOperation,
  readWorkerOutbox,
} from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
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

function Probe() {
  const auth = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(auth.loading)}</span>
      <span data-testid="user">{auth.user ? auth.user.email : "none"}</span>
      <span data-testid="farmId">
        {auth.farmId === null ? "none" : String(auth.farmId)}
      </span>
      <button onClick={() => auth.selectFarm(2)}>select-2</button>
      <button onClick={() => void auth.signOut()}>sign-out</button>
      <button onClick={() => void auth.refreshFarms()}>refresh-farms</button>
    </div>
  );
}

it("offline startup releases the loading gate without attempting server authentication", async () => {
  const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
  let refreshes = 0;
  server.use(http.post("/api/auth/refresh", () => {
    refreshes++;
    return HttpResponse.json({ detail: "Unavailable" }, { status: 503 });
  }));
  try {
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"));
    expect(screen.getByTestId("user")).toHaveTextContent("none");
    expect(refreshes).toBe(0);
  } finally { online.mockRestore(); }
});

/** A page-style consumer: URL-only cache key, farm scope carried only by the
 *  X-Farm-Id header the api client stamps on, and re-rendered by the farm
 *  selection like every real page. Every value it has ever rendered is
 *  recorded, so a one-frame flash of the previous farm's rows is a failure
 *  and not merely a final-state mismatch. */
function AnimalsPanel({ rendered }: { rendered: string[] }) {
  const { farmId } = useAuth();
  const { data } = useQuery({
    queryKey: ["/api/animals"],
    queryFn: ({ signal }) =>
      apiFetch<{ id: number; tag_number: string }[]>("/api/animals", { signal }),
  });
  const tags = (data ?? []).map((animal) => animal.tag_number).join(",");
  rendered.push(tags);
  return (
    <span data-testid="animals" data-farm={farmId ?? "none"}>
      {tags}
    </span>
  );
}

/** Hands the raw signOut promise to the test: the button swallows it, and
 *  whether that promise is still pending is exactly what is under test. */
function SignOutCapture({ capture }: { capture: (signOut: () => Promise<void>) => void }) {
  const { signOut } = useAuth();
  useEffect(() => capture(signOut), [capture, signOut]);
  return null;
}

/** A farm in a zone whose calendar date differs from the product default
 *  (Asia/Kolkata) for the instant used below — the only way a timezone reset
 *  is observable at all. */
const DESERT_FARM = [
  {
    id: 7,
    name: "Desert Farm",
    location: "Phoenix",
    timezone: "America/Phoenix",
    role: null,
  },
];
/** 07:30 on the 10th in Kolkata, still 19:00 on the 9th in Phoenix. */
const INSTANT = new Date("2026-08-10T02:00:00Z");

async function expectLoaded() {
  await waitFor(() =>
    expect(screen.getByTestId("loading")).toHaveTextContent("false"),
  );
}

/** Records the X-Farm-Id every later request carries; "unset" means the
 *  request never happened. */
function captureFarmScope(): () => string | null {
  let farmHeader: string | null = "unset";
  server.use(
    http.get("/api/animals", ({ request }) => {
      farmHeader = request.headers.get("X-Farm-Id");
      return HttpResponse.json([]);
    }),
  );
  return () => farmHeader;
}

function acceptLogout(): () => number {
  let calls = 0;
  server.use(
    http.post("/api/auth/logout", () => {
      calls += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return () => calls;
}

describe("AuthProvider teardown — module-level scopes reset with the session", () => {
  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    setAccessToken(null);
    setCurrentFarmId(null);
    vi.stubGlobal("indexedDB", new IDBFactory());
    clearWorkerOutboxBackoff();
  });

  it("stops stamping the signed-out farm on later requests", async () => {
    // X-Farm-Id lives in the api client, not React. A request fired after
    // sign-out (a background refetch, or the next operator on a shared
    // terminal) must not be scoped to the previous session's tenant.
    acceptLogout();
    const farmScope = captureFarmScope();

    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("farmId")).toHaveTextContent("1");
    await apiFetch("/api/animals");
    expect(farmScope()).toBe("1");

    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() =>
      expect(screen.getByTestId("user")).toHaveTextContent("none"),
    );

    await apiFetch("/api/animals");
    expect(farmScope()).toBeNull();
  });

  it("clears the worker outbox's 429 backoff on sign-out", async () => {
    acceptLogout();
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    const scopes = { actorScope: "1", farmScope: "1" };
    await persistWorkerOperation("/api/tasks/9/complete", "{}", scopes, { key: "first-key" });
    const throttled = vi.fn().mockRejectedValue(
      Object.assign(new Error("rate limited"), { status: 429, retryAfterSeconds: 3600 }),
    );
    expect((await drainWorkerOutbox(scopes, () => scopes, throttled)).remaining).toBe(1);
    expect(throttled).toHaveBeenCalledTimes(1);

    const gated = vi.fn().mockResolvedValue({});
    await drainWorkerOutbox(scopes, () => scopes, gated);
    expect(gated).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));

    const nextActor = { actorScope: "8", farmScope: "1" };
    await persistWorkerOperation("/api/tasks/10/complete", "{}", nextActor, { key: "next-key" });
    const sent = vi.fn().mockResolvedValue({});
    expect((await drainWorkerOutbox(nextActor, () => nextActor, sent)).replayed).toBe(1);
    expect(sent).toHaveBeenCalledTimes(1);
    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({ state: "pending" });
  });

  it("returns date-only business rules to the default zone on sign-out", async () => {
    // Schemas and non-React helpers read the active farm timezone straight
    // out of format.ts. Leaving the signed-out farm's zone installed would
    // date the next session's "today" by the previous tenant's calendar.
    acceptLogout();
    server.use(http.get("/api/auth/farms", () => HttpResponse.json(DESERT_FARM)));

    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    expect(screen.getByTestId("farmId")).toHaveTextContent("7");
    expect(farmToday(INSTANT)).toBe("2026-08-09");

    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() =>
      expect(screen.getByTestId("user")).toHaveTextContent("none"),
    );

    expect(farmToday(INSTANT)).toBe("2026-08-10");
  });

  it("stops stamping a farm once the last membership disappears", async () => {
    const farmScope = captureFarmScope();

    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    await apiFetch("/api/animals");
    expect(farmScope()).toBe("1");

    // Removed from the farm server-side while the tab stayed open.
    server.use(http.get("/api/auth/farms", () => HttpResponse.json([])));
    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    await waitFor(() =>
      expect(screen.getByTestId("farmId")).toHaveTextContent("none"),
    );

    await apiFetch("/api/animals");
    expect(farmScope()).toBeNull();
  });

  it("returns date-only business rules to the default zone when the last membership disappears", async () => {
    server.use(http.get("/api/auth/farms", () => HttpResponse.json(DESERT_FARM)));

    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    expect(farmToday(INSTANT)).toBe("2026-08-09");

    server.use(http.get("/api/auth/farms", () => HttpResponse.json([])));
    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    await waitFor(() =>
      expect(screen.getByTestId("farmId")).toHaveTextContent("none"),
    );

    expect(farmToday(INSTANT)).toBe("2026-08-10");
  });
});

describe("AuthProvider teardown — unresolved worker actions retain their owner", () => {
  const scopes = { actorScope: "1", farmScope: "1" };

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    setAccessToken(null);
    setCurrentFarmId(null);
    vi.stubGlobal("indexedDB", new IDBFactory());
    clearWorkerOutboxBackoff();
  });

  it("keeps the original operation and key through a forced logout and re-login", async () => {
    renderWithProviders(<Probe />);
    await expectLoaded();
    await persistWorkerOperation("/api/tasks/9/complete", "{}", scopes, { key: "field-key" });
    server.use(
      http.post("/api/tasks/9/complete", () => HttpResponse.json({ detail: "Expired" }, { status: 401 })),
      http.post("/api/auth/refresh", () => new HttpResponse(null, { status: 401 })),
    );

    expect(await drainWorkerOutbox(scopes)).toEqual({ replayed: 0, remaining: 1, rejected: 0 });
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    expect(replaceMock).toHaveBeenCalledWith("/login");
    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({ idempotencyKey: "field-key", state: "pending" });

    setAccessToken("signed-in-again", 1);
    setCurrentFarmId("1");
    const send = vi.fn().mockResolvedValue({});
    expect((await drainWorkerOutbox(scopes, () => scopes, send)).replayed).toBe(1);
    expect(send.mock.calls[0][0]).toMatchObject({ path: "/api/tasks/9/complete", idempotencyKey: "field-key" });
  });

  it("preserves unresolved duties and unimported legacy data on explicit sign-out", async () => {
    acceptLogout();
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();
    await persistWorkerOperation("/api/tasks/9/complete", "{}", scopes, { key: "field-key" });
    const legacy = "legacy data awaiting import";
    localStorage.setItem(OFFLINE_QUEUE_STORAGE_KEY, legacy);

    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    expect(localStorage.getItem(OFFLINE_QUEUE_STORAGE_KEY)).toBe(legacy);
    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({ state: "pending", idempotencyKey: "field-key" });
  });

  it("never exposes or replays the previous actor's saved duty under the next actor", async () => {
    await persistWorkerOperation("/api/tasks/9/complete", "{}", scopes, { key: "previous-key" });
    const nextActor = { actorScope: "42", farmScope: "1" };
    const send = vi.fn().mockResolvedValue({});

    expect(await drainWorkerOutbox(nextActor, () => nextActor, send)).toEqual({ replayed: 0, remaining: 0, rejected: 0 });
    expect(send).not.toHaveBeenCalled();
    expect(await readWorkerOutbox(nextActor)).toEqual([]);
    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({ idempotencyKey: "previous-key", state: "pending" });
  });
});

describe("AuthProvider teardown — previous-farm data never reaches the new scope", () => {
  /** Answers /api/animals with rows tagged by the X-Farm-Id that was on the
   *  request. One call is parked on demand so a response can still be on the
   *  wire when the farm transition happens; that one is tagged STALE. */
  function farmScopedAnimals(state: {
    park: boolean;
    started: number;
    aborted: boolean;
    release: () => void;
    parked: Promise<void>;
  }) {
    server.use(
      http.get("/api/animals", async ({ request }) => {
        const farm = request.headers.get("X-Farm-Id");
        if (!state.park) {
          return HttpResponse.json([{ id: 1, tag_number: `LIVE-${farm}` }]);
        }
        state.park = false;
        state.started += 1;
        request.signal.addEventListener("abort", () => {
          state.aborted = true;
        });
        await state.parked;
        return HttpResponse.json([{ id: 2, tag_number: `STALE-${farm}` }]);
      }),
    );
  }

  function parkState() {
    let release!: () => void;
    const parked = new Promise<void>((resolve) => {
      release = resolve;
    });
    return { park: false, started: 0, aborted: false, release, parked };
  }

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    setAccessToken(null);
    setCurrentFarmId(null);
  });

  it("aborts a farm-1 request still on the wire when the operator switches to farm 2", async () => {
    // Cache keys carry no farm id, so a response that left with the OLD
    // X-Farm-Id would otherwise settle into the fresh cache and render
    // another tenant's animals under the new farm's heading.
    const state = parkState();
    server.use(
      http.get("/api/auth/farms", () =>
        HttpResponse.json([
          { id: 1, name: "Farm One", location: null, role: null },
          { id: 2, name: "Farm Two", location: null, role: null },
        ]),
      ),
    );
    farmScopedAnimals(state);

    const rendered: string[] = [];
    const user = userEvent.setup();
    const { queryClient } = renderWithProviders(
      <>
        <Probe />
        <AnimalsPanel rendered={rendered} />
      </>,
    );
    await expectLoaded();
    await waitFor(() =>
      expect(screen.getByTestId("animals")).toHaveTextContent("LIVE-1"),
    );

    state.park = true;
    void queryClient.refetchQueries({ queryKey: ["/api/animals"] });
    await waitFor(() => expect(state.started).toBe(1));
    rendered.length = 0;

    await user.click(screen.getByRole("button", { name: "select-2" }));
    await act(async () => {
      state.release();
      await settle(20);
    });

    expect(state.aborted).toBe(true);
    await waitFor(() =>
      expect(screen.getByTestId("animals")).toHaveTextContent("LIVE-2"),
    );
    expect(rendered.filter((tags) => tags.startsWith("STALE"))).toEqual([]);
  });

  it("aborts a request still on the wire when the last membership disappears", async () => {
    // Losing the final farm is a transition too: the parked response would
    // otherwise repopulate a cache the operator no longer has access to.
    const state = parkState();
    farmScopedAnimals(state);

    const rendered: string[] = [];
    const user = userEvent.setup();
    const { queryClient } = renderWithProviders(
      <>
        <Probe />
        <AnimalsPanel rendered={rendered} />
      </>,
    );
    await expectLoaded();
    await waitFor(() =>
      expect(screen.getByTestId("animals")).toHaveTextContent("LIVE-1"),
    );

    state.park = true;
    void queryClient.refetchQueries({ queryKey: ["/api/animals"] });
    await waitFor(() => expect(state.started).toBe(1));
    rendered.length = 0;

    server.use(http.get("/api/auth/farms", () => HttpResponse.json([])));
    await user.click(screen.getByRole("button", { name: "refresh-farms" }));
    await waitFor(() =>
      expect(screen.getByTestId("farmId")).toHaveTextContent("none"),
    );
    await act(async () => {
      state.release();
      await settle(20);
    });

    expect(state.aborted).toBe(true);
    expect(rendered.filter((tags) => tags.startsWith("STALE"))).toEqual([]);
  });
});

describe("AuthProvider signOut — the returned promise tracks the revocation", () => {
  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    setAccessToken(null);
    setCurrentFarmId(null);
  });

  it("stays pending until the server revocation settles", async () => {
    // Local teardown deliberately does not wait on the network, but callers
    // that await signOut() (the account dialog, e2e flows) are told the
    // server session is gone. Resolving early would make that a lie.
    let releaseLogout!: () => void;
    const parkedLogout = new Promise<void>((resolve) => {
      releaseLogout = resolve;
    });
    const order: string[] = [];
    let logoutStarted = false;
    server.use(
      http.post("/api/auth/logout", async () => {
        logoutStarted = true;
        await parkedLogout;
        order.push("revoked");
        return new HttpResponse(null, { status: 204 });
      }),
    );

    let signOut!: () => Promise<void>;
    renderWithProviders(
      <>
        <Probe />
        <SignOutCapture
          capture={(fn) => {
            signOut = fn;
          }}
        />
      </>,
    );
    await expectLoaded();

    let flight!: Promise<void>;
    await act(async () => {
      flight = signOut();
      void flight.then(() => order.push("settled"));
    });
    await waitFor(() => expect(logoutStarted).toBe(true));
    // Local state is already gone while the revocation is still on the wire.
    expect(screen.getByTestId("user")).toHaveTextContent("none");
    await act(async () => {
      await settle(0);
    });
    expect(order).toEqual([]);

    await act(async () => {
      releaseLogout();
      await flight;
    });
    expect(order).toEqual(["revoked", "settled"]);
  });

  it("lets the operator retry a sign-out whose revocation never reached the server", async () => {
    // The revocation is coalesced only while its flight is live. Once a
    // failed attempt has settled, a second click has to reach the server
    // again — otherwise the refresh cookie the first attempt failed to revoke
    // stays valid for the rest of its life with no way to try again.
    let logoutCalls = 0;
    server.use(
      http.post("/api/auth/logout", () => {
        logoutCalls += 1;
        return HttpResponse.error();
      }),
    );

    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await expectLoaded();

    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(logoutCalls).toBe(1));
    await waitFor(() =>
      expect(screen.getByTestId("user")).toHaveTextContent("none"),
    );
    // Let the failed flight settle and release its coalescing slot.
    await act(async () => {
      await settle(0);
    });
    replaceMock.mockClear();

    await user.click(screen.getByRole("button", { name: "sign-out" }));

    await waitFor(() => expect(logoutCalls).toBe(2));
    expect(replaceMock).toHaveBeenCalledWith("/login");
  });
});

/** Hands signIn to the test, for the tablet-setup (sessionOnly) and normal
 *  sign-in variants. */
function SessionCapture({ capture }: { capture: (auth: ReturnType<typeof useAuth>) => void }) {
  const auth = useAuth();
  useEffect(() => capture(auth), [capture, auth]);
  return null;
}

describe("AuthProvider — an End shift that never reached the server is finished later (security-07)", () => {
  // The persisted marker's storage key. Written literally so the test pins
  // the durable contract rather than whatever the module exports.
  const MARKER = "herdly.pendingRevocation.v1";
  const SESSION = { access_token: "worker-token", user: { id: 9, email: "ravi@farm.in", name: "Ravi" } };

  type Calls = { refresh: number; logout: { bearer: string | null }[] };

  /** The bootstrap refresh would restore Ravi's session; the logout answer
   *  is set per phase. */
  function routeAuth(logoutAnswer: { current: () => Response }): Calls {
    const calls: Calls = { refresh: 0, logout: [] };
    server.use(
      http.post("/api/auth/refresh", () => {
        calls.refresh += 1;
        return HttpResponse.json(SESSION);
      }),
      http.post("/api/auth/logout", ({ request }) => {
        calls.logout.push({ bearer: request.headers.get("Authorization") });
        return logoutAnswer.current();
      }),
      http.post("/api/auth/logout-session", () => new HttpResponse(null, { status: 204 })),
    );
    return calls;
  }

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    setAccessToken(null);
    setCurrentFarmId(null);
    vi.stubGlobal("indexedDB", new IDBFactory());
    clearWorkerOutboxBackoff();
  });

  it("an offline sign-out persists the revocation, and the next launch revokes the cookie instead of refreshing", async () => {
    const answer = { current: () => HttpResponse.error() as Response };
    const calls = routeAuth(answer);
    const user = userEvent.setup();
    const first = renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("ravi@farm.in"));
    expect(calls.refresh).toBe(1);

    // End shift with no signal: the logout never reaches the server.
    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(calls.logout).toHaveLength(1));
    expect(calls.logout[0]?.bearer).toBe("Bearer worker-token");
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("none"));
    await act(async () => {
      await settle(0);
    });
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    first.unmount();

    // Next morning the tablet launches with signal. The refresh cookie is
    // still Ravi's: the launch must revoke it, never refresh it.
    answer.current = () => new HttpResponse(null, { status: 204 });
    renderWithProviders(<Probe />);
    await expectLoaded();
    await waitFor(() => expect(calls.logout).toHaveLength(2));
    expect(calls.logout[1]?.bearer).toBeNull();
    await waitFor(() => expect(localStorage.getItem(MARKER)).toBeNull());
    await act(async () => {
      await settle();
    });
    expect(calls.refresh).toBe(1);
    expect(screen.getByTestId("user")).toHaveTextContent("none");
  });

  it("keeps the revocation pending on a 503, stays signed out, and finishes it when the tablet comes online", async () => {
    localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.now(), id: "end-shift-1" }));
    const answer = { current: () => HttpResponse.json({ detail: "Unavailable" }, { status: 503 }) as Response };
    const calls = routeAuth(answer);
    renderWithProviders(<Probe />);
    await expectLoaded();
    await waitFor(() => expect(calls.logout).toHaveLength(1));
    await act(async () => {
      await settle();
    });
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    expect(calls.refresh).toBe(0);
    expect(screen.getByTestId("user")).toHaveTextContent("none");

    answer.current = () => new HttpResponse(null, { status: 204 });
    await act(async () => {
      window.dispatchEvent(new Event("online"));
    });
    await waitFor(() => expect(calls.logout).toHaveLength(2));
    expect(calls.logout[1]?.bearer).toBeNull();
    await waitFor(() => expect(localStorage.getItem(MARKER)).toBeNull());
    expect(calls.refresh).toBe(0);
    expect(screen.getByTestId("user")).toHaveTextContent("none");
  });

  it("retries a pending revocation when the signed-out tablet becomes visible again", async () => {
    localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.now(), id: "end-shift-2" }));
    const answer = { current: () => HttpResponse.error() as Response };
    const calls = routeAuth(answer);
    renderWithProviders(<Probe />);
    await expectLoaded();
    await waitFor(() => expect(calls.logout).toHaveLength(1));
    await act(async () => {
      await settle();
    });
    expect(localStorage.getItem(MARKER)).not.toBeNull();

    answer.current = () => new HttpResponse(null, { status: 204 });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(localStorage.getItem(MARKER)).toBeNull());
    expect(calls.logout).toHaveLength(2);
    expect(calls.refresh).toBe(0);
  });

  it("an offline launch neither refreshes nor revokes, and keeps the revocation pending", async () => {
    const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.now(), id: "end-shift-3" }));
    const calls = routeAuth({ current: () => new HttpResponse(null, { status: 204 }) });
    try {
      renderWithProviders(<Probe />);
      await expectLoaded();
      await act(async () => {
        await settle();
      });
      expect(calls.refresh).toBe(0);
      expect(calls.logout).toHaveLength(0);
      expect(localStorage.getItem(MARKER)).not.toBeNull();
      expect(screen.getByTestId("user")).toHaveTextContent("none");
    } finally {
      online.mockRestore();
    }
  });

  it("a sign-out the server answers leaves nothing pending", async () => {
    const calls = routeAuth({ current: () => new HttpResponse(null, { status: 204 }) });
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("ravi@farm.in"));
    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(calls.logout).toHaveLength(1));
    await act(async () => {
      await settle(0);
    });
    expect(localStorage.getItem(MARKER)).toBeNull();
  });

  it("revokes the jar's cookie by itself when the server says it belongs to another session", async () => {
    // Another tab replaced the cookie with a different account; this sign-out
    // signs every tab out, so that cookie must not survive either.
    const answers = [
      () => HttpResponse.json({ detail: "Refresh cookie and bearer token identify different accounts" }, { status: 401 }) as Response,
      () => new HttpResponse(null, { status: 204 }),
    ];
    const calls = routeAuth({ current: () => (answers.shift() ?? (() => new HttpResponse(null, { status: 204 })))() });
    const user = userEvent.setup();
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("ravi@farm.in"));
    await user.click(screen.getByRole("button", { name: "sign-out" }));
    await waitFor(() => expect(calls.logout).toHaveLength(2));
    expect(calls.logout.map((call) => call.bearer)).toEqual(["Bearer worker-token", null]);
    await waitFor(() => expect(localStorage.getItem(MARKER)).toBeNull());
  });

  it("a normal sign-in clears a pending revocation; a cookie-free tablet setup keeps it", async () => {
    localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.now(), id: "end-shift-4" }));
    const calls = routeAuth({ current: () => HttpResponse.json({ detail: "Unavailable" }, { status: 503 }) });
    let auth!: ReturnType<typeof useAuth>;
    renderWithProviders(
      <>
        <Probe />
        <SessionCapture capture={(value) => { auth = value; }} />
      </>,
    );
    await expectLoaded();
    await waitFor(() => expect(calls.logout).toHaveLength(1));
    await act(async () => {
      await settle();
    });
    expect(localStorage.getItem(MARKER)).not.toBeNull();

    // The manager's tablet setup is cookie-free: Ravi's cookie stays in the
    // jar, so the revocation stays pending through it and its sign-out.
    await act(async () => {
      await auth.signIn("setup-token", { id: 4, email: "manager@farm.in", name: "Manager", must_change_password: false, totp_state: "ACTIVE" }, { sessionOnly: true });
    });
    expect(screen.getByTestId("user")).toHaveTextContent("manager@farm.in");
    expect(localStorage.getItem(MARKER)).not.toBeNull();
    await act(async () => {
      await auth.signOut({ sessionOnly: true });
    });
    expect(localStorage.getItem(MARKER)).not.toBeNull();

    // A normal sign-in's response replaced the cookie: nothing left to revoke.
    await act(async () => {
      await auth.signIn("bob-token", { id: 12, email: "bob@farm.in", name: "Bob", must_change_password: false, totp_state: null });
    });
    expect(screen.getByTestId("user")).toHaveTextContent("bob@farm.in");
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(calls.refresh).toBe(0);
  });
});
