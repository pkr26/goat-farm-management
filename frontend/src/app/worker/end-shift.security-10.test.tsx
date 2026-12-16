/**
 * security-10 (fe-worker-offline-5): End shift must never depend on reading
 * the tablet's saved duties.
 *
 * End shift reads the worker outbox only to say how many saved duties have
 * not been sent. Before the fix, a tablet whose IndexedDB could not be opened
 * or read (site data blocked, a damaged store, an aborted import of an older
 * build's queue) answered End shift with 'Too many saved duties' and left the
 * worker signed in, so the next person to pick the tablet up worked as him.
 * Now the tablet asks once, saying it could not check the saved duties, and
 * confirming signs him out through security-07's durable sign-out. Signing
 * out deletes nothing: his unsent duties stay on the tablet for him.
 *
 * End to end through the real AuthProvider and the real worker outbox.
 */

import { IDBFactory } from "fake-indexeddb";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { OFFLINE_QUEUE_STORAGE_KEY } from "@/lib/offline-queue";
import {
  clearWorkerOutboxBackoff,
  persistWorkerOperation,
  readWorkerOutbox,
  WORKER_OUTBOX_DB,
} from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";

const { replace, navState } = vi.hoisted(() => ({
  replace: vi.fn(),
  navState: { pathname: "/worker" },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const MARKER = "herdly.pendingRevocation.v1";
const RAVI = {
  access_token: "ravi-grant",
  token_type: "bearer",
  user: { id: 9, email: "ravi@farm.in", name: "Ravi", must_change_password: false },
};
const RAVI_SCOPE = { actorScope: "9", farmScope: "3" };
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];

const UNKNOWN_TITLE = "End shift?";
const UNKNOWN =
  "This tablet could not check its saved duties. Ending the shift will not delete any duties saved on this tablet.";
const UNREADABLE =
  "This tablet could not read its saved duties, so it cannot send them right now. If this keeps happening, tell the manager.";
const QUEUE_FULL = "Too many saved duties — reconnect before saving more.";

function SessionProbe() {
  const { user } = useAuth();
  return <span data-testid="session-user">{user?.email ?? "signed out"}</span>;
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

async function setOutboxSequence(value: number): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const request = indexedDB.open(WORKER_OUTBOX_DB, 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const database = request.result;
      const transaction = database.transaction("meta", "readwrite");
      transaction.objectStore("meta").put({ key: "sequence", value });
      transaction.oncomplete = () => { database.close(); resolve(); };
      transaction.onabort = () => { database.close(); reject(transaction.error); };
    };
  });
}

/** Ravi saved two duties with no signal. An older build's queue is still in
 * localStorage and the outbox's counter is stale, so importing it aborts and
 * every read of the outbox fails, while his two duties sit in the store. */
async function raviHasUnsentDutiesTheTabletCannotRead(): Promise<{ ids: string[]; legacy: string }> {
  const ids: string[] = [];
  for (const task of [41, 42]) {
    ids.push((await persistWorkerOperation(`/api/tasks/${task}/complete`, undefined, RAVI_SCOPE)).id);
  }
  await setOutboxSequence(0);
  const legacy = JSON.stringify([{
    v: 1, id: "older-build-1", ...RAVI_SCOPE, path: "/api/tasks/45/complete", method: "POST",
    body: null, queuedAt: Date.now(), headers: { "Idempotency-Key": "older-build-key-1" },
  }]);
  localStorage.setItem(OFFLINE_QUEUE_STORAGE_KEY, legacy);
  await expect(readWorkerOutbox(RAVI_SCOPE)).rejects.toThrow();
  return { ids, legacy };
}

let calls: { refresh: number; logout: (string | null)[]; duties: string[] };
let logoutAnswer: () => Response;

function raviOnTheBoard() {
  return renderWithProviders(
    <LanguageProvider>
      <SessionProbe />
      <WorkerShell><p>duty board</p></WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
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
  calls = { refresh: 0, logout: [], duties: [] };
  logoutAnswer = () => new HttpResponse(null, { status: 204 });
  server.use(
    http.post("/api/auth/refresh", () => {
      calls.refresh += 1;
      return HttpResponse.json(RAVI);
    }),
    http.post("/api/auth/logout", ({ request }) => {
      calls.logout.push(request.headers.get("Authorization"));
      return logoutAnswer();
    }),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.post("/api/tasks/:id/:action", ({ request }) => {
      calls.duties.push(new URL(request.url).pathname);
      return HttpResponse.json({ detail: "unexpected" }, { status: 500 });
    }),
  );
});

describe("End shift when the tablet cannot read its saved duties (security-10)", () => {
  it.each([
    ["site data blocked: no IndexedDB at all", () => vi.stubGlobal("indexedDB", undefined)],
    ["a damaged store: IndexedDB fails to open", () => vi.stubGlobal("indexedDB", unopenableIndexedDB())],
  ])("%s — End shift asks once and signs Ravi out", async (_name, breakStorage) => {
    breakStorage();
    const user = userEvent.setup();
    raviOnTheBoard();
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));
    // The shell's own read fails first: it names the failure, not a full queue.
    expect(await screen.findByRole("alert")).toHaveTextContent(UNREADABLE);
    expect(screen.queryByText(QUEUE_FULL)).not.toBeInTheDocument();

    await user.click(screen.getByTestId("end-shift"));
    const dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    expect(dialog).toHaveTextContent(UNKNOWN);
    // Still Ravi until he answers.
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in");
    expect(calls.logout).toEqual([]);

    await user.click(within(dialog).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(calls.logout).toEqual(["Bearer ravi-grant"]);
    expect(replace).toHaveBeenCalledWith("/worker/login");
    await waitFor(() => expect(localStorage.getItem(MARKER)).toBeNull());
    expect(screen.queryByTestId("end-shift")).not.toBeInTheDocument();
    expect(calls.duties).toEqual([]);
  });

  it("an aborted import of an older build's queue: Ravi is signed out and his unsent duties stay on the tablet", async () => {
    const { ids, legacy } = await raviHasUnsentDutiesTheTabletCannotRead();
    const user = userEvent.setup();
    raviOnTheBoard();
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));
    expect(await screen.findByRole("alert")).toHaveTextContent(UNREADABLE);

    await user.click(screen.getByTestId("end-shift"));
    const dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    expect(dialog).toHaveTextContent(UNKNOWN);
    await user.click(within(dialog).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(calls.logout).toEqual(["Bearer ravi-grant"]);
    expect(replace).toHaveBeenCalledWith("/worker/login");

    // Nothing was deleted or sent: the older build's queue is untouched and,
    // once it is set aside, Ravi's two duties are still waiting for him.
    expect(localStorage.getItem(OFFLINE_QUEUE_STORAGE_KEY)).toBe(legacy);
    localStorage.removeItem(OFFLINE_QUEUE_STORAGE_KEY);
    const kept = await readWorkerOutbox(RAVI_SCOPE);
    expect(kept.map((operation) => operation.id)).toEqual(ids);
    expect(kept.every((operation) => operation.state === "pending")).toBe(true);
    expect(calls.duties).toEqual([]);
  });

  it("with no signal as well: the sign-out stays owed (security-07) and the PIN pad says so", async () => {
    vi.stubGlobal("indexedDB", undefined);
    logoutAnswer = () => HttpResponse.error() as Response;
    const user = userEvent.setup();
    raviOnTheBoard();
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));

    await user.click(await screen.findByTestId("end-shift"));
    await user.click(within(await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE })).getByTestId("end-shift-confirm"));

    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(calls.logout).toEqual(["Bearer ravi-grant"]);
    expect(replace).toHaveBeenCalledWith("/worker/login");
    expect(await screen.findByTestId("worker-pending-revocation")).toHaveTextContent(
      "Sign-out will finish when the tablet is back online.",
    );
    expect(localStorage.getItem(MARKER)).not.toBeNull();
  });

  it("cancelling keeps Ravi signed in on the board", async () => {
    vi.stubGlobal("indexedDB", undefined);
    const user = userEvent.setup();
    raviOnTheBoard();
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));

    await user.click(await screen.findByTestId("end-shift"));
    await user.click(within(await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE })).getByTestId("end-shift-cancel"));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in");
    expect(screen.getByTestId("worker-identity")).toHaveTextContent("Ravi");
    expect(calls.logout).toEqual([]);
    expect(replace).not.toHaveBeenCalledWith("/worker/login");
  });

  it("on a Telugu tablet the question and the alert are in Telugu", async () => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    vi.stubGlobal("indexedDB", undefined);
    const user = userEvent.setup();
    raviOnTheBoard();
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("ravi@farm.in"));
    await waitFor(() => expect(document.documentElement.lang).toBe("te"));
    expect(await screen.findByRole("alert")).toHaveTextContent(te["worker.outboxUnreadable"]!);

    await user.click(screen.getByTestId("end-shift"));
    const dialog = await screen.findByRole("alertdialog", { name: te["worker.endShiftConfirm.title_unknown"]! });
    expect(dialog).toHaveTextContent(te["worker.endShiftConfirm.description_unknown"]!);
    expect(within(dialog).getByTestId("end-shift-confirm")).toHaveTextContent(te["worker.endShiftConfirm.confirm"]!);

    await user.click(within(dialog).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(screen.getByTestId("session-user")).toHaveTextContent("signed out"));
    expect(calls.logout).toEqual(["Bearer ravi-grant"]);
  });
});
