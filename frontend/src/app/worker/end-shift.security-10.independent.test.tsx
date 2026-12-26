/**
 * security-10 (fe-worker-offline-5), independent tester's end-to-end cases.
 *
 * The real AuthProvider, worker shell, PIN pad and worker outbox, over
 * fake-indexeddb and a small stateful fake of the auth API (the tablet's
 * refresh cookie and which refresh families are still live), so each case
 * can check what matters on a shared tablet: who is signed in afterwards,
 * whose session the server still honours, and that no saved duty was
 * deleted or sent.
 *
 * The implementer's cases cover an IndexedDB that is missing, one that fails
 * to open and an aborted legacy import. These add the failures they leave
 * out: a store that never answers (the five-second wait, end to end), an
 * outbox a newer build has upgraded, a damaged outbox with no operations
 * store, the tablet recovering, and the next worker's handover on the same
 * mounted shell.
 */

import { IDBFactory } from "fake-indexeddb";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { usePathname } from "next/navigation";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import {
  clearWorkerOutboxBackoff,
  persistWorkerOperation,
  readWorkerOutbox,
  WORKER_OUTBOX_DB,
} from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerLoginPage from "./login/page";
import { WorkerShell } from "./layout";

const { replace, navState } = vi.hoisted(() => {
  const navState = { pathname: "/worker" };
  // A Next navigation keeps the /worker layout mounted and only swaps the
  // page under it; the next render reads the new path.
  const replace = vi.fn((path: string) => {
    navState.pathname = path;
  });
  return { replace, navState };
});

vi.mock("next/navigation", () => {
  const router = { replace, push: vi.fn(), prefetch: vi.fn() };
  return {
    useRouter: () => router,
    usePathname: () => navState.pathname,
    useSearchParams: () => new URLSearchParams(),
    useParams: () => ({}),
  };
});

const MARKER = "herdly.pendingRevocation.v1";
const PIN = "4321";
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const WORKERS: Record<number, { id: number; email: string; name: string; must_change_password: boolean }> = {
  21: { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false },
  22: { id: 10, email: "sita@farm.in", name: "Sita", must_change_password: false },
};
const RAVI_SCOPE = { actorScope: "9", farmScope: "3" };

const UNKNOWN_TITLE = en["worker.endShiftConfirm.title_unknown"];
const UNKNOWN = en["worker.endShiftConfirm.description_unknown"];
const UNREADABLE = en["worker.outboxUnreadable"];
const QUEUE_FULL = en["worker.queueFull"];

/** The stateful part of the fake auth API. */
let api: {
  jar: string | null;
  live: Map<string, boolean>;
  owner: Map<string, number>;
  seq: number;
  logout: (string | null)[];
  duties: string[];
};

/** The navigator.onLine spy of a case that takes the signal away. */
let offline: { mockRestore: () => void } | null = null;

function newFamily(name: string, userId: number): string {
  api.seq += 1;
  const family = `${name.toLowerCase()}-${api.seq}`;
  api.live.set(family, true);
  api.owner.set(family, userId);
  return family;
}

function liveFamilies(): string[] {
  return [...api.live.entries()].filter(([, live]) => live).map(([family]) => family);
}

function workerOf(family: string) {
  return Object.values(WORKERS).find((worker) => worker.id === api.owner.get(family)) ?? WORKERS[21];
}

function installFakeAuthApi(): void {
  server.use(
    http.post("/api/auth/refresh", () => {
      const family = api.jar;
      if (family === null || api.live.get(family) !== true) {
        return HttpResponse.json({ detail: "Invalid or expired refresh token" }, { status: 401 });
      }
      return HttpResponse.json({ access_token: `${family}.grant`, token_type: "bearer", user: workerOf(family) });
    }),
    http.post("/api/auth/logout", ({ request }) => {
      const header = request.headers.get("Authorization");
      api.logout.push(header);
      const bearer = header === null ? null : header.replace(/^Bearer /, "").split(".")[0] ?? null;
      const revoked = api.jar ?? bearer;
      if (revoked !== null) api.live.set(revoked, false);
      api.jar = null;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/auth/worker-login", async ({ request }) => {
      const body = (await request.json()) as { membership_id: number; pin: string };
      const worker = WORKERS[body.membership_id];
      if (worker === undefined || body.pin !== PIN) {
        return HttpResponse.json({ detail: "Invalid PIN." }, { status: 401 });
      }
      const family = newFamily(worker.name, worker.id);
      api.jar = family;
      return HttpResponse.json({ access_token: `${family}.grant`, token_type: "bearer", user: worker });
    }),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({
        items: [
          { membership_id: 21, display_name: "Ravi" },
          { membership_id: 22, display_name: "Sita" },
        ],
        next_after_membership_id: null,
      }),
    ),
    http.post("/api/tasks/:id/:action", ({ request }) => {
      api.duties.push(new URL(request.url).pathname);
      return HttpResponse.json({ detail: "unexpected" }, { status: 500 });
    }),
  );
}

function SessionProbe() {
  const { user } = useAuth();
  return <span data-testid="session-user">{user?.email ?? "signed out"}</span>;
}

/** The page under the /worker layout, chosen by the current path. */
function WorkerPage() {
  return usePathname() === "/worker/login" ? <WorkerLoginPage /> : <p>duty board</p>;
}

/** Ravi is signed in on the board, his cookie in the tablet's jar. */
async function raviOnTheBoard() {
  api.jar = newFamily("Ravi", 9);
  const view = renderWithProviders(
    <LanguageProvider>
      <SessionProbe />
      <WorkerShell><WorkerPage /></WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));
  return { view, ravi: api.jar };
}

/** An IndexedDB whose open never calls back, like a stalled store. */
function stalledIndexedDB() {
  let opens = 0;
  return {
    factory: { open: () => { opens += 1; return {}; } },
    opens: () => opens,
  };
}

/** An IndexedDB whose every open fails, as a damaged backing store does. */
function unopenableIndexedDB() {
  return {
    open() {
      const request: { onerror?: () => void } = {};
      setTimeout(() => request.onerror?.(), 0);
      return request;
    },
  };
}

/** Create the outbox database the way another build left it. */
async function createOutboxDatabase(version: number, stores: readonly string[]): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const request = indexedDB.open(WORKER_OUTBOX_DB, version);
    request.onupgradeneeded = () => {
      for (const store of stores) request.result.createObjectStore(store, { keyPath: store === "meta" ? "key" : "id" });
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      request.result.close();
      resolve();
    };
  });
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  localStorage.setItem("herdly.tabletFarm", "3");
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  vi.stubGlobal("indexedDB", new IDBFactory());
  clearWorkerOutboxBackoff();
  replace.mockClear();
  navState.pathname = "/worker";
  api = { jar: null, live: new Map(), owner: new Map(), seq: 0, logout: [], duties: [] };
  installFakeAuthApi();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  offline?.mockRestore();
  offline = null;
});

describe("End shift on a tablet whose saved duties cannot be read (security-10, end to end)", () => {
  it("a store that never answers: after five seconds End shift asks, and confirming signs Ravi out and the server revokes his session", async () => {
    const stalled = stalledIndexedDB();
    vi.stubGlobal("indexedDB", stalled.factory);
    const { ravi } = await raviOnTheBoard();
    const endShift = await screen.findByTestId("end-shift");
    // A stalled store is not a failed one: nothing is said about it.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.click(endShift);
    await advance(4_999);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in");

    await advance(1);
    const dialog = screen.getByRole("alertdialog", { name: UNKNOWN_TITLE });
    expect(dialog).toHaveTextContent(UNKNOWN);
    expect(screen.queryByRole("alert", { hidden: true })).not.toBeInTheDocument();
    expect(api.logout).toEqual([]);

    fireEvent.click(within(dialog).getByTestId("end-shift-confirm"));
    vi.useRealTimers();

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    await waitFor(() => expect(api.logout).toEqual([`Bearer ${ravi}.grant`]));
    expect(api.live.get(ravi!)).toBe(false);
    expect(replace).toHaveBeenLastCalledWith("/worker/login");
    expect(screen.queryByTestId("end-shift")).not.toBeInTheDocument();
    await waitFor(() => expect(localStorage.getItem(MARKER)).toBeNull());
    // The stalled store was only ever asked to open; nothing was sent.
    expect(stalled.opens()).toBeGreaterThan(0);
    expect(api.duties).toEqual([]);
  });

  it.each<[string, () => Promise<void>]>([
    ["an outbox a newer build has upgraded (version 2)", () => createOutboxDatabase(2, ["operations", "meta"])],
    ["a damaged outbox with no operations store", () => createOutboxDatabase(1, ["meta"])],
  ])("%s: the red line says the duties could not be read, End shift asks, and confirming signs Ravi out", async (_name, damage) => {
    await damage();
    await expect(readWorkerOutbox(RAVI_SCOPE)).rejects.toBeDefined();
    const user = userEvent.setup();
    const { ravi } = await raviOnTheBoard();

    expect(await screen.findByRole("alert")).toHaveTextContent(UNREADABLE);
    expect(screen.queryByText(QUEUE_FULL)).not.toBeInTheDocument();

    await user.click(screen.getByTestId("end-shift"));
    const dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    expect(dialog).toHaveTextContent(UNKNOWN);
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in");

    await user.click(within(dialog).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    await waitFor(() => expect(api.logout).toEqual([`Bearer ${ravi}.grant`]));
    expect(api.live.get(ravi!)).toBe(false);
    expect(replace).toHaveBeenLastCalledWith("/worker/login");
    expect(api.duties).toEqual([]);
  });

  it("the tablet recovers: the red line goes away, and End shift counts Ravi's unsent duty again", async () => {
    vi.stubGlobal("indexedDB", unopenableIndexedDB());
    const user = userEvent.setup();
    await raviOnTheBoard();
    expect(await screen.findByRole("alert")).toHaveTextContent(UNREADABLE);

    // The signal drops (so the duty stays unsent) and the store works again,
    // holding one duty Ravi saved with no signal.
    offline = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    vi.stubGlobal("indexedDB", new IDBFactory());
    await persistWorkerOperation("/api/tasks/41/complete", undefined, RAVI_SCOPE);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });

    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.getByTestId("worker-queue-depth")).toBeInTheDocument();
    await user.click(screen.getByTestId("end-shift"));
    const dialog = await screen.findByRole("alertdialog", { name: en["worker.endShiftConfirm.title"] });
    expect(dialog).toHaveTextContent(en["worker.endShiftConfirm.description_one"].replace("{count}", "1"));
    expect(dialog).not.toHaveTextContent(UNKNOWN);
    await user.click(within(dialog).getByTestId("end-shift-cancel"));
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in");
    expect(api.logout).toEqual([]);
  });

  it("the next worker: after Ravi ends his shift on a tablet that cannot read its saved duties, Sita signs in on the same shell, sees her own board with no question left from Ravi, and only her session is live", async () => {
    vi.stubGlobal("indexedDB", undefined);
    const user = userEvent.setup();
    const { ravi } = await raviOnTheBoard();
    expect(await screen.findByRole("alert")).toHaveTextContent(UNREADABLE);

    await user.click(screen.getByTestId("end-shift"));
    await user.click(within(await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE })).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    await waitFor(() => expect(api.live.get(ravi!)).toBe(false));

    // The PIN pad, under the same mounted shell.
    await user.click(await screen.findByRole("button", { name: "Sita" }));
    for (const digit of PIN) await user.click(screen.getByTestId(`pin-key-${digit}`));
    await user.click(screen.getByTestId("pin-sign-in"));

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("sita@farm.in"));
    await waitFor(() => expect(screen.getByTestId("worker-identity")).toHaveTextContent("Sita"));
    expect(screen.getByText("duty board")).toBeInTheDocument();
    // Nothing of Ravi's question is left for Sita to answer.
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(liveFamilies()).toEqual([api.jar]);
    expect(api.jar).toMatch(/^sita-/);
    // Her own read fails the same way, and the line says so in its own words.
    expect(await screen.findByRole("alert")).toHaveTextContent(UNREADABLE);
    expect(screen.queryByText(QUEUE_FULL)).not.toBeInTheDocument();

    // Sita can end her shift the same way.
    await user.click(screen.getByTestId("end-shift"));
    const dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    await user.click(within(dialog).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    await waitFor(() => expect(liveFamilies()).toEqual([]));
    expect(api.duties).toEqual([]);
  });
});
