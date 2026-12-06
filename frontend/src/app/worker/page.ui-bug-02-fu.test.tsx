/**
 * ui-bug-02-fu on the worker tablet board.
 *
 * D1: a duty's refusal closes once Done on THAT duty goes through; Done on
 * another duty leaves it on screen.
 *
 * D2: permissions that are still loading, or failed to load, are not "No duty
 * access on this account". The board used to replace every duty (today's
 * vaccination included) with advice to ask a manager whenever a reconnect's
 * permissions refetch failed, and flashed that advice on every load.
 *
 * R1: a board the server refused to load says so (and to tell the manager),
 * instead of "Check the signal".
 */

import { onlineManager } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";
import WorkerBoardPage from "./page";

const { navState, authState, outboxState } = vi.hoisted(() => ({
  navState: { pathname: "/worker" },
  authState: { mustChangePassword: false },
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
    user: {
      id: 7,
      email: "pin@farm.in",
      name: "Pin Worker",
      must_change_password: authState.mustChangePassword,
    },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

// The shell's outbox drain is covered by its own tests: keep it inert here.
// Saving a duty action on the tablet can fail once (a blocked or full store).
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

const TODAY = new Date().toISOString().slice(0, 10);

function duty(id: number, title: string) {
  return {
    id,
    title,
    due_date: TODAY,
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
    created_at: "2026-11-27T01:00:00Z",
    updated_at: "2026-11-27T01:00:00Z",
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
  authState.mustChangePassword = false;
  outboxState.failNextSave = false;
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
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

describe("a duty's refusal and its retry (ui-bug-02-fu D1)", () => {
  it("closes duty 7's failure once Done on duty 7 goes through", async () => {
    let posts = 0;
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
      http.post("/api/tasks/:id/complete", () => {
        posts += 1;
        return HttpResponse.json({ ...duty(7, "Give PPR vaccine"), status: "DONE" });
      }),
    );
    // The tablet could not save the first tap, so it was never sent. (A 500
    // or a dropped signal is saved and sent later, with an info toast, and a
    // refused 4xx holds the duty for review, so neither ends in a retry.)
    outboxState.failNextSave = true;
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <WorkerBoardPage />
        <Toaster />
      </>,
      createTestQueryClient(),
    );

    await user.click(await screen.findByTestId("complete-7"));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(posts).toBe(0);

    // The card is back to pending; the worker taps Done again.
    await waitFor(() => expect(screen.getByTestId("complete-7")).toBeEnabled());
    await user.click(screen.getByTestId("complete-7"));
    await waitFor(() => expect(posts).toBe(1));
    await waitFor(() => expect(screen.getByText("Marked done.")).toBeInTheDocument());
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
    // And it does not come back once the confirmation has gone.
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(0);
  });

  it("keeps duty 7's refusal on screen when Done on duty 8 goes through", async () => {
    server.use(
      http.get("/api/tasks", () =>
        HttpResponse.json(board([duty(7, "Give PPR vaccine"), duty(8, "Clean water trough")])),
      ),
      http.post("/api/tasks/:id/complete", ({ params }) =>
        Number(params.id) === 7
          ? HttpResponse.json({ detail: "Task is not pending" }, { status: 409 })
          : HttpResponse.json({ ...duty(8, "Clean water trough"), status: "DONE" }),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <WorkerBoardPage />
        <Toaster />
      </>,
      createTestQueryClient(),
    );

    await user.click(await screen.findByTestId("complete-7"));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId("complete-8")).toBeEnabled());
    await user.click(screen.getByTestId("complete-8"));
    await waitFor(() => expect(screen.getByText("Marked done.")).toBeInTheDocument());
    // Past the confirmation's own exit: duty 7's refusal is still there.
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);
    expect(errorToasts()[0]).toHaveTextContent("This duty is already closed.");
  });
});

describe("permissions loading or failed are not 'no duty access' (ui-bug-02-fu D2)", () => {
  it("shows the board's loading line while permissions load, never the no-access advice", async () => {
    server.use(
      http.get("/api/auth/permissions", async () => {
        await delay("infinite");
        return HttpResponse.json({ is_owner: false, permissions: [] });
      }),
    );
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    expect(await screen.findByRole("status")).toHaveTextContent("Loading…");
    // Give the old flash a chance to appear.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows one 'Duties could not load' alert with the shell, whose Retry reloads permissions", async () => {
    let permissionReads = 0;
    let available = false;
    server.use(
      http.get("/api/auth/permissions", () => {
        permissionReads += 1;
        return available
          ? HttpResponse.json({ is_owner: false, permissions: ["tasks.view", "tasks.complete"] })
          : HttpResponse.error();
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
    expect(alert).toHaveTextContent("Check the signal");
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();

    const before = permissionReads;
    available = true;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(permissionReads).toBeGreaterThan(before));
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says 'పనులు లోడ్ కాలేదు' on the Telugu tablet", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(http.get("/api/auth/permissions", () => HttpResponse.error()));
    renderWithProviders(
      <LanguageProvider>
        <WorkerShell>
          <WorkerBoardPage />
        </WorkerShell>
      </LanguageProvider>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(alert).toHaveTextContent("పనులు లోడ్ కాలేదు");
    expect(screen.queryByText("ఈ ఖాతాకు పనుల అనుమతి లేదు")).not.toBeInTheDocument();
  });

  it("shows the no-signal failure, not the no-access advice, while the permissions read waits for the signal", async () => {
    // TanStack pauses an offline read: no error, no answer, an empty set.
    onlineManager.setOnline(false);
    let permissionReads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        permissionReads += 1;
        return HttpResponse.json({ is_owner: false, permissions: ["tasks.view", "tasks.complete"] });
      }),
      http.get("/api/tasks", () => HttpResponse.json(board([duty(7, "Give PPR vaccine")]))),
    );
    renderWithProviders(
      <WorkerShell>
        <WorkerBoardPage />
      </WorkerShell>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(permissionReads).toBe(0);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).toHaveTextContent("This is not an empty list. Check the signal and tap Retry.");
    expect(alert.querySelector("svg.lucide-wifi-off")).not.toBeNull();
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByText("No duty access on this account")).not.toBeInTheDocument();

    // The paused read resumes by itself once the signal is back.
    onlineManager.setOnline(true);
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
    expect(permissionReads).toBe(1);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("still tells a worker whose loaded permissions lack tasks.view to ask for duty access", async () => {
    server.use(permissionsHandler(["health.view"]));
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    expect(await screen.findByText("No duty access on this account")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps the header's permissions alert on the change-password screen, which shows no duties", async () => {
    authState.mustChangePassword = true;
    server.use(http.get("/api/auth/permissions", () => HttpResponse.error()));
    renderWithProviders(
      <WorkerShell>
        <WorkerBoardPage />
      </WorkerShell>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(screen.getByTestId("worker-password-required")).toBeInTheDocument();
  });
});

describe("a board the server refused to load (ui-bug-02-fu R1)", () => {
  it("shows what the server said and to tell the manager, not 'Check the signal'", async () => {
    server.use(
      http.get("/api/tasks", () =>
        HttpResponse.json({ detail: "Duties are unavailable right now." }, { status: 503 }),
      ),
    );
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).toHaveTextContent("Duties are unavailable right now.");
    expect(alert).toHaveTextContent(
      "The server answered with an error. Tap Retry; if it keeps happening, tell the manager.",
    );
    expect(alert).not.toHaveTextContent("Check the signal");
    expect(alert.querySelector("svg.lucide-wifi-off")).toBeNull();
    expect(alert.querySelector("svg.lucide-triangle-alert")).not.toBeNull();
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("keeps 'Check the signal' and the no-signal icon when the request never reached the server", async () => {
    server.use(http.get("/api/tasks", () => HttpResponse.error()));
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).toHaveTextContent("This is not an empty list. Check the signal and tap Retry.");
    expect(alert).not.toHaveTextContent("The server answered with an error.");
    expect(alert.querySelector("svg.lucide-wifi-off")).not.toBeNull();
  });

  it("keeps 'Check the signal' when the tablet is offline, whatever the error", async () => {
    const onLine = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    try {
      server.use(
        http.get("/api/tasks", () => HttpResponse.json({ detail: "Gateway timeout" }, { status: 504 })),
      );
      renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("Check the signal");
      expect(alert).not.toHaveTextContent("The server answered with an error.");
    } finally {
      onLine.mockRestore();
    }
  });

  it("keeps 'Check the signal' for a 401 whose token refresh never reached the server", async () => {
    // The board read is answered 401 (the access token ran out), then the
    // refresh is lost to the signal: the client keeps the session and the
    // read fails with that 401. Retry works once the signal is back, so this
    // is not "Your session ended — sign in again".
    let signalDown = false;
    let boardReads = 0;
    server.use(
      http.post("/api/auth/refresh", () =>
        signalDown
          ? HttpResponse.error()
          : HttpResponse.json({
              access_token: "worker-test-token",
              user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
            }),
      ),
      http.get("/api/tasks", () => {
        boardReads += 1;
        if (boardReads === 1) {
          signalDown = true;
          return HttpResponse.json(
            { detail: "Invalid or expired token", code: "UNAUTHENTICATED" },
            { status: 401 },
          );
        }
        return HttpResponse.json(board([duty(7, "Give PPR vaccine")]));
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const alert = await screen.findByRole("alert");
    expect(currentRequestScope()?.actorScope).toBe("7");
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).toHaveTextContent("This is not an empty list. Check the signal and tap Retry.");
    expect(alert).not.toHaveTextContent(/sign in again/i);
    expect(alert).not.toHaveTextContent("The server answered with an error.");
    expect(alert.querySelector("svg.lucide-wifi-off")).not.toBeNull();

    signalDown = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Give PPR vaccine")).toBeInTheDocument();
  });

  it("keeps the server's own words for a refusal that is not a 401", async () => {
    server.use(
      http.get("/api/tasks", () =>
        HttpResponse.json({ detail: "Not allowed", code: "PERMISSION_DENIED" }, { status: 403 }),
      ),
    );
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "The server answered with an error. Tap Retry; if it keeps happening, tell the manager.",
    );
    expect(alert).not.toHaveTextContent("Check the signal");
  });

  it("says the server text in Telugu on the Telugu tablet", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(
      http.get("/api/tasks", () => HttpResponse.json({ detail: "board unavailable" }, { status: 503 })),
    );
    renderWithProviders(
      <LanguageProvider>
        <WorkerBoardPage />
      </LanguageProvider>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("పనులు లోడ్ కాలేదు");
    expect(alert).toHaveTextContent(
      "సర్వర్ లోపం చూపింది. మళ్ళీ ప్రయత్నించు నొక్కండి; ఇలాగే జరిగితే మేనేజర్‌కు చెప్పండి.",
    );
  });
});
