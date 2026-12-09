/**
 * ui-bug-02-fu on the worker tablet board, independent checks.
 *
 * D2: permissions that have not loaded are never "No duty access on this
 * account": not while they load, not when the load failed, and not while the
 * read waits for the signal to come back. R1: a board that failed to load
 * says "Check the signal" whenever the session is fine and only the signal
 * failed, and never sends the worker to sign in again for it. D1: a duty's
 * refusal closes once Done or Skip on THAT duty goes through; any action on
 * another duty leaves it.
 */

import { onlineManager, QueryClient } from "@tanstack/react-query";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { getPermissionsApiAuthPermissionsGetQueryKey } from "@/api/generated/endpoints";
import { Toaster } from "@/components/ui/sonner";
import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";
import WorkerBoardPage from "./page";

const { navState, outboxState } = vi.hoisted(() => ({
  navState: { pathname: "/worker" },
  outboxState: { failNextSave: false },
}));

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
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

// The shell's outbox drain has its own tests: keep it inert here. Saving a
// duty action on the tablet can fail once (a blocked or full store).
vi.mock("@/lib/worker-outbox", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/worker-outbox")>();
  return {
    ...original,
    startWorkerOutbox: vi.fn(() => vi.fn()),
    readWorkerOutbox: vi.fn(async () => []),
    persistWorkerOperation: vi.fn(
      (...args: Parameters<typeof original.persistWorkerOperation>) => {
        if (outboxState.failNextSave) {
          outboxState.failNextSave = false;
          return Promise.reject(new original.OutboxStorageError());
        }
        return original.persistWorkerOperation(...args);
      },
    ),
  };
});

const DUE = "2026-12-06";
const ALL_DUTY_PERMISSIONS = ["tasks.view", "tasks.complete"];

function duty(id: number, title: string) {
  return {
    id,
    title,
    due_date: DUE,
    category: "OTHER",
    status: "PENDING",
    priority: null,
    notes: null,
    animal_id: null,
    animal_tag: null,
    assigned_role_id: null,
    assigned_user_id: 7,
    assigned_role_name: null,
    breeding_record_id: null,
    purchase_batch_id: null,
    recurring_series_id: null,
    recur_days: null,
    auto_generated: false,
    action_url: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    rejected_by_id: null,
    rejected_at: null,
    skip_reason: null,
    skipped_by_id: null,
    skipped_at: null,
    created_at: "2026-12-06T01:00:00Z",
    updated_at: "2026-12-06T01:00:00Z",
    title_key: null,
    title_args: {},
  };
}

function board(duties: ReturnType<typeof duty>[]) {
  return {
    today: duties,
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    totals: { today: duties.length, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
  };
}

/** The backend's 401 for an access token that has run out (deps.py). */
const EXPIRED_TOKEN = { detail: "Invalid or expired token", code: "UNAUTHENTICATED" };

/** While true, the signal is down: the token refresh never reaches the server. */
let signalDown = false;

beforeAll(() => {
  // sonner's system-theme detection needs matchMedia, which jsdom lacks.
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
  Object.defineProperty(navigator, "serviceWorker", {
    value: { register: vi.fn(() => Promise.resolve({ update: () => Promise.resolve() })) },
    configurable: true,
  });
});

beforeEach(() => {
  window.localStorage.clear();
  navState.pathname = "/worker";
  outboxState.failNextSave = false;
  signalDown = false;
  onlineManager.setOnline(true);
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  server.use(
    http.post("/api/auth/refresh", () =>
      signalDown
        ? HttpResponse.error()
        : HttpResponse.json({
            access_token: "worker-test-token",
            user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
          }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
  );
});

afterEach(async () => {
  onlineManager.setOnline(true);
  toast.dismiss();
  // Let sonner's dismiss frames and its 200 ms exit run on real timers.
  await new Promise((resolve) => setTimeout(resolve, 400));
  setCurrentFarmId(null);
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

function errorToasts(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'));
}

function renderBoard(queryClient = createTestQueryClient()) {
  return renderWithProviders(
    <>
      <WorkerBoardPage />
      <Toaster />
    </>,
    queryClient,
  );
}

describe("permissions that have not loaded are not 'no duty access' (ui-bug-02-fu D2 independent)", () => {
  it("never tells a worker to ask for duty access while the permissions read waits for the signal", async () => {
    // The tablet is offline when the board opens: the read waits for the
    // signal instead of failing, and nothing about the account is known.
    onlineManager.setOnline(false);
    let permissionReads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        permissionReads += 1;
        return HttpResponse.json({ is_owner: false, permissions: ALL_DUTY_PERMISSIONS });
      }),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    renderBoard();

    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(permissionReads).toBe(0);
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();
    expect(screen.queryByText(/Ask a manager to grant duty access/)).not.toBeInTheDocument();

    // The signal returns: the board loads its duties.
    onlineManager.setOnline(true);
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
  });

  it("never tells a worker to ask for duty access when the signal drops during the first permissions read", async () => {
    // The production client retries a failed read once; the drop takes the
    // tablet offline before that retry, so the retry waits for the signal.
    const queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: 1, retryDelay: 10, refetchOnWindowFocus: false },
        mutations: { retry: false },
      },
    });
    let permissionReads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        permissionReads += 1;
        if (permissionReads === 1) {
          onlineManager.setOnline(false);
          return HttpResponse.error();
        }
        return HttpResponse.json({ is_owner: false, permissions: ALL_DUTY_PERMISSIONS });
      }),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    renderBoard(queryClient);

    await waitFor(() => expect(permissionReads).toBe(1));
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();

    onlineManager.setOnline(true);
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
  });

  it("shows one 'Duties could not load' alert, not the no-access advice, when the server fails the permissions read, and Retry brings the duties back", async () => {
    let available = false;
    let permissionReads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        permissionReads += 1;
        return available
          ? HttpResponse.json({ is_owner: false, permissions: ALL_DUTY_PERMISSIONS })
          : HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 });
      }),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <WorkerShell>
        <WorkerBoardPage />
      </WorkerShell>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(alert).toHaveTextContent("Duties could not load");
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();

    const before = permissionReads;
    available = true;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(permissionReads).toBeGreaterThan(before));
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the Telugu loading line, never the Telugu no-access advice, while permissions load", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(
      http.get("/api/auth/permissions", async () => {
        await delay("infinite");
        return HttpResponse.json({ is_owner: false, permissions: [] });
      }),
    );
    renderWithProviders(
      <LanguageProvider>
        <WorkerBoardPage />
      </LanguageProvider>,
      createTestQueryClient(),
    );

    expect(await screen.findByRole("status")).toHaveTextContent("లోడ్ అవుతోంది…");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText("ఈ ఖాతాకు పనుల అనుమతి లేదు")).not.toBeInTheDocument();
  });
});

describe("a load that failed while the session is fine never says to sign in again (ui-bug-02-fu R1 independent)", () => {
  it("keeps 'Check the signal' when the board's token refresh could not reach the server", async () => {
    // The tablet sat idle past the 30-minute access token. On wake the board
    // read reaches the server and is answered 401; the signal then drops and
    // the refresh never arrives. The client keeps the session ("unavailable")
    // and the board's read fails with that 401.
    server.use(
      http.get("/api/tasks", () => {
        signalDown = true;
        return HttpResponse.json(EXPIRED_TOKEN, { status: 401 });
      }),
    );
    renderBoard();

    const alert = await screen.findByRole("alert");
    // The session did not end: the client still holds the worker's token.
    expect(currentRequestScope()?.actorScope).toBe("7");
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).not.toHaveTextContent(/sign in again/i);
    expect(alert).toHaveTextContent("Check the signal");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("keeps 'Check the signal' when the permissions' token refresh could not reach the server", async () => {
    server.use(
      http.get("/api/auth/permissions", () => {
        signalDown = true;
        return HttpResponse.json(EXPIRED_TOKEN, { status: 401 });
      }),
    );
    renderWithProviders(
      <WorkerShell>
        <WorkerBoardPage />
      </WorkerShell>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).not.toHaveTextContent(/sign in again/i);
    expect(alert).toHaveTextContent("Check the signal");
  });

  it("tells a Telugu worker to check the signal, not to sign in again, after a refresh that could not reach the server", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(
      http.get("/api/tasks", () => {
        signalDown = true;
        return HttpResponse.json(EXPIRED_TOKEN, { status: 401 });
      }),
    );
    renderWithProviders(
      <LanguageProvider>
        <WorkerBoardPage />
      </LanguageProvider>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("పనులు లోడ్ కాలేదు");
    expect(alert).not.toHaveTextContent("మళ్లీ సైన్ ఇన్ చేయండి");
    expect(alert).toHaveTextContent("ఇది ఖాళీ జాబితా కాదు. సిగ్నల్ చూసి మళ్ళీ ప్రయత్నించు నొక్కండి.");
  });
});

describe("a duty's refusal and the next action (ui-bug-02-fu D1 independent)", () => {
  it("raises no error for Done answered 500: it is saved to send, as before", async () => {
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
      http.post("/api/tasks/:id/complete", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    renderBoard();

    await user.click(await screen.findByTestId("complete-7"));
    expect(await screen.findByText("Saved — will send when online.")).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(errorToasts()).toHaveLength(0);
  });

  it("keeps duty 7's refusal when Skip on duty 8 goes through", async () => {
    server.use(
      http.get("/api/tasks", () =>
        HttpResponse.json(board([duty(7, "Give PPR vaccine"), duty(8, "Clean water trough")])),
      ),
      http.post("/api/tasks/:id/complete", () =>
        HttpResponse.json({ detail: "Task is not pending" }, { status: 409 }),
      ),
      http.post("/api/tasks/:id/skip", () =>
        HttpResponse.json({ ...duty(8, "Clean water trough"), status: "SKIPPED" }),
      ),
    );
    const user = userEvent.setup();
    renderBoard();

    await user.click(await screen.findByTestId("complete-7"));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId("skip-8")).toBeEnabled());
    await user.click(screen.getByTestId("skip-8"));
    await waitFor(() => expect(screen.getByText("Skipped.")).toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);
    expect(errorToasts()[0]).toHaveTextContent("This duty is already closed.");
  });

  it("closes duty 7's failure once Skip on duty 7 goes through", async () => {
    let skips = 0;
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
      http.post("/api/tasks/:id/skip", () => {
        skips += 1;
        return HttpResponse.json({ ...duty(7, "Give PPR vaccine"), status: "SKIPPED" });
      }),
    );
    // The tablet could not save the Done tap, so it was never sent.
    outboxState.failNextSave = true;
    const user = userEvent.setup();
    renderBoard();

    await user.click(await screen.findByTestId("complete-7"));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId("skip-7")).toBeEnabled());
    await user.click(screen.getByTestId("skip-7"));
    await waitFor(() => expect(skips).toBe(1));
    await waitFor(() => expect(screen.getByText("Skipped.")).toBeInTheDocument());
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });
});

describe("permissions that loaded and then could not be read again (ui-bug-02-fu D2 independent, round 2)", () => {
  it("replaces a loaded board with one 'Duties could not load' alert, never the no-access advice, when a later permissions read fails", async () => {
    // The board loaded with the worker's duty access; a reconnect's
    // permissions read then fails on the server. usePermissions fails closed
    // (the cached grant is not used), and that empty set is not a denial.
    let failing = false;
    let permissionReads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        permissionReads += 1;
        return failing
          ? HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 })
          : HttpResponse.json({ is_owner: false, permissions: ALL_DUTY_PERMISSIONS });
      }),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    const queryClient = createTestQueryClient();
    const user = userEvent.setup();
    renderWithProviders(
      <WorkerShell>
        <WorkerBoardPage />
      </WorkerShell>,
      queryClient,
    );
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();

    failing = true;
    await act(async () => {
      await queryClient
        .refetchQueries({ queryKey: getPermissionsApiAuthPermissionsGetQueryKey() })
        .catch(() => {});
    });
    const alert = await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(alert).toHaveTextContent("Duties could not load");
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();
    expect(screen.queryByText(/Ask a manager to grant duty access/)).not.toBeInTheDocument();

    // Retry reads the permissions again and the duties come back.
    const before = permissionReads;
    failing = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(permissionReads).toBeGreaterThan(before));
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps a loaded board, with no failure, while a later permissions read waits for the signal", async () => {
    // The answer is already known: a re-read paused offline is not a failure
    // and must not hide the duties the worker can still act on.
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ is_owner: false, permissions: ALL_DUTY_PERMISSIONS }),
      ),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    const queryClient = createTestQueryClient();
    renderBoard(queryClient);
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();

    onlineManager.setOnline(false);
    await act(async () => {
      void queryClient.invalidateQueries({ queryKey: getPermissionsApiAuthPermissionsGetQueryKey() });
      await new Promise((resolve) => setTimeout(resolve, 100));
    });
    expect(screen.getByText("Give PPR vaccine")).toBeInTheDocument();
    expect(screen.queryByText("Duties could not load")).not.toBeInTheDocument();
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();
    expect(screen.getByTestId("complete-7")).toBeEnabled();
  });

  it("says the server text on the Telugu tablet, not the Telugu no-access advice, when a later permissions read fails", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    let failing = false;
    server.use(
      http.get("/api/auth/permissions", () =>
        failing
          ? HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 })
          : HttpResponse.json({ is_owner: false, permissions: ALL_DUTY_PERMISSIONS }),
      ),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    const queryClient = createTestQueryClient();
    renderWithProviders(
      <LanguageProvider>
        <WorkerBoardPage />
      </LanguageProvider>,
      queryClient,
    );
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();

    failing = true;
    await act(async () => {
      await queryClient
        .refetchQueries({ queryKey: getPermissionsApiAuthPermissionsGetQueryKey() })
        .catch(() => {});
    });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("పనులు లోడ్ కాలేదు");
    expect(alert).toHaveTextContent(
      "సర్వర్ లోపం చూపింది. మళ్ళీ ప్రయత్నించు నొక్కండి; ఇలాగే జరిగితే మేనేజర్‌కు చెప్పండి.",
    );
    expect(screen.queryByText("ఈ ఖాతాకు పనుల అనుమతి లేదు")).not.toBeInTheDocument();
  });
});

describe("the same failure on two duties, and permissions that answer after a failure (ui-bug-02-fu independent, round 3)", () => {
  it("keeps two duties' identical failures as two toasts, and Done on one closes only its own", async () => {
    let posts: number[] = [];
    server.use(
      http.get("/api/tasks", () =>
        HttpResponse.json(board([duty(7, "Give PPR vaccine"), duty(8, "Clean water trough")])),
      ),
      http.post("/api/tasks/:id/complete", ({ params }) => {
        posts = [...posts, Number(params.id)];
        return HttpResponse.json({
          ...duty(Number(params.id), Number(params.id) === 7 ? "Give PPR vaccine" : "Clean water trough"),
          status: "DONE",
        });
      }),
    );
    const user = userEvent.setup();
    renderBoard();

    // The tablet cannot save either tap: both say the same words.
    outboxState.failNextSave = true;
    await user.click(await screen.findByTestId("complete-7"));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId("complete-8")).toBeEnabled());
    outboxState.failNextSave = true;
    await user.click(screen.getByTestId("complete-8"));
    // Two duties, two failures: the second does not replace the first.
    await waitFor(() => expect(errorToasts()).toHaveLength(2));
    for (const item of errorToasts()) {
      expect(item).toHaveTextContent("Too many saved duties — reconnect before saving more.");
    }
    expect(posts).toEqual([]);

    // Done on duty 7 goes through: only duty 7's failure closes.
    await waitFor(() => expect(screen.getByTestId("complete-7")).toBeEnabled());
    await user.click(screen.getByTestId("complete-7"));
    await waitFor(() => expect(posts).toEqual([7]));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);

    // The one left is duty 8's: Done on duty 8 closes it.
    await waitFor(() => expect(screen.getByTestId("complete-8")).toBeEnabled());
    await user.click(screen.getByTestId("complete-8"));
    await waitFor(() => expect(posts).toEqual([7, 8]));
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("closes a duty's save failure once the same duty is saved to send later (the signal dropped)", async () => {
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
      http.post("/api/tasks/:id/complete", () => HttpResponse.error()),
    );
    const user = userEvent.setup();
    renderBoard();

    outboxState.failNextSave = true;
    await user.click(await screen.findByTestId("complete-7"));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));

    // The second tap is kept on the tablet and will be sent with its key:
    // the "too many saved duties" failure no longer applies to this duty.
    await waitFor(() => expect(screen.getByTestId("complete-7")).toBeEnabled());
    await user.click(screen.getByTestId("complete-7"));
    expect(await screen.findByText("Saved — will send when online.")).toBeInTheDocument();
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("shows the no-access advice only once a Retry after a failed permissions read answers without duty access", async () => {
    let failing = true;
    let taskReads = 0;
    server.use(
      http.get("/api/auth/permissions", () =>
        failing
          ? HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 })
          : HttpResponse.json({ is_owner: false, permissions: ["dashboard.view"] }),
      ),
      http.get("/api/tasks", () => {
        taskReads += 1;
        return HttpResponse.json(board([duty(7, "Give PPR vaccine")]));
      }),
    );
    const user = userEvent.setup();
    renderBoard();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Duties could not load");
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();

    failing = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    // Now the account's real grant is known, and it has no duty access.
    expect(await screen.findByText("No duty access on this account")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(taskReads).toBe(0);
  });

  it("keeps the loading line, never the Telugu no-access advice, while the first permissions read is still on its way", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(
      http.get("/api/auth/permissions", async () => {
        await delay(800);
        return HttpResponse.json({ is_owner: false, permissions: ALL_DUTY_PERMISSIONS });
      }),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    renderWithProviders(
      <LanguageProvider>
        <WorkerShell>
          <WorkerBoardPage />
        </WorkerShell>
      </LanguageProvider>,
      createTestQueryClient(),
    );

    // Well before the permissions answer: never the advice to ask a manager.
    await screen.findByTestId("end-shift");
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(screen.queryByText("ఈ ఖాతాకు పనుల అనుమతి లేదు")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("లోడ్ అవుతోంది…");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
    expect(screen.queryByText("ఈ ఖాతాకు పనుల అనుమతి లేదు")).not.toBeInTheDocument();
  });
});
