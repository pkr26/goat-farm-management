/**
 * Worker shell session gates, retained field work, language defaults, queue receipts
 * and service-worker registration.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { OutboxStorageError, type WorkerOperation } from "@/lib/worker-outbox";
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

// duties-06: the tablet's farm pin moved from the layout to lib/tablet-farm.ts.
import { readTabletFarmId, TABLET_FARM_STORAGE_KEY, writeTabletFarmId } from "@/lib/tablet-farm";

import WorkerLayout, { WorkerShell } from "./layout";

const {
  pushMock,
  replaceMock,
  signOutMock,
  authState,
  navState,
  queueDepthMock,
  startWorkersMock,
  readOutboxMock,
  clearAcceptedMock,
  confirmDraftMock,
  discardDraftMock,
  resolveReviewMock,
  toastSuccessMock,
  toastErrorMock,
  swRegistration,
  swRegisterMock,
  catalogLoadMock,
} = vi.hoisted(() => ({
  pushMock: vi.fn(),
  replaceMock: vi.fn(),
  signOutMock: vi.fn<() => Promise<void>>(() => Promise.resolve()),
  authState: {
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker" } as
      | { id: number; email: string; name: string | null; must_change_password?: boolean }
      | null,
    farmId: 3 as number | null,
    loading: false,
  },
  navState: { pathname: "/worker" },
  queueDepthMock: vi.fn<
    (scopes?: { actorScope: string; farmScope: string }) => number
  >(() => 0),
  startWorkersMock: vi.fn(),
  readOutboxMock: vi.fn(),
  clearAcceptedMock: vi.fn(),
  confirmDraftMock: vi.fn(),
  discardDraftMock: vi.fn(),
  resolveReviewMock: vi.fn(),
  toastSuccessMock: vi.fn(),
  toastErrorMock: vi.fn(),
  swRegistration: { update: vi.fn<() => Promise<void>>(() => Promise.resolve()) },
  swRegisterMock: vi.fn(),
  catalogLoadMock: vi.fn<(language: "en" | "te") => Promise<void>>(),
}));

// Observe the shell's Telugu catalog fetch; the provider keeps its own loader.
vi.mock("@/lib/i18n", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/i18n")>();
  catalogLoadMock.mockImplementation(original.loadLanguageCatalog);
  return { ...original, loadLanguageCatalog: catalogLoadMock };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: signOutMock,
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

// Observe the shell boundary; persistence and replay are covered by worker-outbox tests.
vi.mock("@/lib/worker-outbox", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  startWorkerOutbox: startWorkersMock,
  readWorkerOutbox: readOutboxMock,
  clearAcceptedWorkerReceipts: clearAcceptedMock,
  confirmOfflineWorkerDraft: confirmDraftMock,
  discardOfflineWorkerDraft: discardDraftMock,
  resolveWorkerReviewReceipt: resolveReviewMock,
}));
vi.mock("@/lib/toast", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/toast")>();
  return { ...original, toast: { ...original.toast, success: toastSuccessMock, error: toastErrorMock } };
});

function pendingRecords(count: number): WorkerOperation[] {
  return Array.from({ length: count }, (_, index) => ({
    id: String(index), path: `/api/tasks/${index + 1}/complete`, method: "POST", body: null,
    idempotencyKey: `key-${index}`, queuedAt: Date.now(), state: "pending", actorScope: "7", farmScope: "3",
  }));
}

beforeAll(() => {
  swRegisterMock.mockResolvedValue(swRegistration);
  Object.defineProperty(navigator, "serviceWorker", {
    value: { register: swRegisterMock },
    configurable: true,
  });
});

beforeEach(() => {
  setAccessToken("worker-test-token", 7); setCurrentFarmId("3");
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({ access_token: "worker-test-token", user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false } })),
    http.get("/api/auth/farms", () => HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }])),
  );
  pushMock.mockClear();
  replaceMock.mockClear();
  signOutMock.mockClear();
  authState.user = { id: 7, email: "pin@farm.in", name: "Pin Worker" };
  authState.farmId = 3;
  authState.loading = false;
  navState.pathname = "/worker";
  queueDepthMock.mockReset().mockReturnValue(0);
  startWorkersMock.mockClear();
  startWorkersMock.mockImplementation((getScopes: () => { actorScope: string; farmScope: string } | null, onChange: (records: WorkerOperation[]) => void) => {
    const scope = getScopes();
    if (scope) onChange(pendingRecords(queueDepthMock({ actorScope: scope.actorScope, farmScope: scope.farmScope })));
    return vi.fn();
  });
  readOutboxMock.mockReset().mockImplementation(async () => pendingRecords(queueDepthMock()));
  clearAcceptedMock.mockReset().mockResolvedValue(2);
  confirmDraftMock.mockReset().mockResolvedValue(true);
  discardDraftMock.mockReset().mockResolvedValue(true);
  resolveReviewMock.mockReset().mockResolvedValue(true);
  toastSuccessMock.mockClear(); toastErrorMock.mockClear();
  swRegistration.update.mockClear();
  swRegisterMock.mockClear();
  catalogLoadMock.mockClear();
  window.localStorage.clear();
});

function renderShell(children = <p>duty board</p>) {
  return renderWithProviders(<WorkerShell>{children}</WorkerShell>, createTestQueryClient());
}

function acceptedReceipts(): WorkerOperation[] {
  return pendingRecords(2).map((record, index) => ({ ...record, id: `accepted-${index}`, state: "sent" }));
}

function showAcceptedReceipts(): WorkerOperation[] {
  const records = [pendingRecords(1)[0], ...acceptedReceipts()];
  startWorkersMock.mockImplementation((_getScope: unknown, onChange: (items: WorkerOperation[]) => void) => {
    onChange(records); return vi.fn();
  });
  readOutboxMock.mockResolvedValue(records);
  return records;
}

/** duties-10: the saved-duties panel opens by itself while a saved duty
 * needs review, so the worker finds it open; a tap on its title would close
 * it. */
async function expectReceiptsOpenedByThemselves() {
  const title = await screen.findByText("Saved duties and delivery receipts");
  expect(title.closest("details")).toHaveAttribute("open");
}

describe("WorkerShell accepted receipt cleanup", () => {
  it("confirms the exact accepted count and clears once only after explicit consent", async () => {
    const records = showAcceptedReceipts();
    let complete!: (count: number) => void;
    clearAcceptedMock.mockImplementation(() => new Promise<number>((resolve) => { complete = resolve; }));
    const user = userEvent.setup(); renderShell();
    await user.click(await screen.findByText("Saved duties and delivery receipts"));
    await user.click(screen.getByTestId("worker-clear-accepted"));
    const dialog = await screen.findByRole("alertdialog", { name: "Clear accepted receipts?" });
    expect(within(dialog).getByText(/Remove 2 accepted receipts/)).toHaveTextContent("Pending duties and duties needing review will stay saved.");
    expect(clearAcceptedMock).not.toHaveBeenCalled();
    await user.click(within(dialog).getByTestId("worker-clear-accepted-cancel"));
    expect(clearAcceptedMock).not.toHaveBeenCalled();
    await user.click(screen.getByTestId("worker-clear-accepted"));
    const confirm = await screen.findByTestId("worker-clear-accepted-confirm");
    fireEvent.click(confirm); fireEvent.click(confirm);
    expect(clearAcceptedMock).toHaveBeenCalledTimes(1);
    expect(clearAcceptedMock).toHaveBeenCalledWith(currentRequestScope(), ["accepted-0", "accepted-1"]);
    expect(confirm).toBeDisabled();
    expect(toastSuccessMock).not.toHaveBeenCalled();
    complete(2);
    await waitFor(() => expect(toastSuccessMock).toHaveBeenCalledWith("2 accepted receipts cleared."));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.queryByTestId("worker-clear-accepted")).not.toBeInTheDocument();
    expect(screen.getByTestId("worker-receipts")).toHaveTextContent("Waiting to send");
    expect(records[0].state).toBe("pending");
  });

  it("keeps receipts and the confirmation when cleanup storage fails", async () => {
    showAcceptedReceipts(); clearAcceptedMock.mockRejectedValue(new Error("transaction aborted"));
    const user = userEvent.setup(); renderShell();
    await user.click(await screen.findByText("Saved duties and delivery receipts"));
    await user.click(screen.getByTestId("worker-clear-accepted"));
    await user.click(await screen.findByTestId("worker-clear-accepted-confirm"));
    await waitFor(() => expect(toastErrorMock).toHaveBeenCalledWith("Receipts could not be cleared. Your saved duties are still on this tablet."));
    expect(toastSuccessMock).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog", { name: "Clear accepted receipts?" })).toBeInTheDocument();
    expect(screen.getByTestId("worker-receipts")).toHaveTextContent("Accepted by the server");
    expect(screen.getByTestId("worker-receipts")).toHaveTextContent("Waiting to send");
  });

  it.each(["new identity", "same farm leave and return"])("an old confirmation cannot clear receipts after %s", async (change) => {
    showAcceptedReceipts(); const user = userEvent.setup(); renderShell();
    await user.click(await screen.findByText("Saved duties and delivery receipts"));
    await user.click(screen.getByTestId("worker-clear-accepted"));
    const confirm = await screen.findByTestId("worker-clear-accepted-confirm");
    if (change === "new identity") setAccessToken("new-worker", 8);
    else { setCurrentFarmId("4"); setCurrentFarmId("3"); }
    fireEvent.click(confirm);
    expect(clearAcceptedMock).not.toHaveBeenCalled();
    expect(toastSuccessMock).not.toHaveBeenCalled();
  });

  it("does not open an old worker's confirmation when its pending receipt read resolves after handover", async () => {
    const records = showAcceptedReceipts();
    let complete!: (items: WorkerOperation[]) => void;
    readOutboxMock.mockImplementation(() => new Promise<WorkerOperation[]>((resolve) => { complete = resolve; }));
    const user = userEvent.setup(); renderShell();
    await user.click(await screen.findByText("Saved duties and delivery receipts"));
    const button = screen.getByTestId("worker-clear-accepted");
    fireEvent.click(button); fireEvent.click(button);
    expect(readOutboxMock).toHaveBeenCalledTimes(1);
    setAccessToken("replacement-worker", 8);
    complete(records);
    await waitFor(() => expect(button).not.toBeDisabled());
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(clearAcceptedMock).not.toHaveBeenCalled();
  });

  it("does not apply an old cleanup result or success toast to a newer identity", async () => {
    showAcceptedReceipts();
    let complete!: (count: number) => void;
    clearAcceptedMock.mockImplementation(() => new Promise<number>((resolve) => { complete = resolve; }));
    const user = userEvent.setup(); renderShell();
    await user.click(await screen.findByText("Saved duties and delivery receipts"));
    await user.click(screen.getByTestId("worker-clear-accepted"));
    const confirm = await screen.findByTestId("worker-clear-accepted-confirm");
    fireEvent.click(confirm);
    setAccessToken("replacement-worker", 8); complete(2);
    await waitFor(() => expect(confirm).not.toBeDisabled());
    expect(toastSuccessMock).not.toHaveBeenCalled();
    expect(toastErrorMock).not.toHaveBeenCalled();
  });
});

describe("WorkerShell offline draft confirmation", () => {
  it("requires an explicit same-session confirmation before an offline action becomes pending", async () => {
    const draft: WorkerOperation = {
      ...pendingRecords(1)[0]!, id: "offline-draft-1", state: "review",
      reason: "offline-untrusted",
    };
    startWorkersMock.mockImplementation((_getScope: unknown, onChange: (items: WorkerOperation[]) => void) => {
      onChange([draft]); return vi.fn();
    });
    const user = userEvent.setup(); renderShell();
    await expectReceiptsOpenedByThemselves();
    const confirm = screen.getByTestId("worker-confirm-offline-offline-draft-1");
    expect(confirm).toBeVisible();
    expect(confirmDraftMock).not.toHaveBeenCalled();
    await user.click(confirm);
    await waitFor(() => expect(confirmDraftMock).toHaveBeenCalledWith(
      currentRequestScope(), "offline-draft-1",
    ));
    expect(toastSuccessMock).toHaveBeenCalledWith(
      "Offline action confirmed. It will send when connected.",
    );
    expect(screen.getByTestId("worker-receipts")).toHaveTextContent("Waiting to send");
    expect(screen.queryByTestId("worker-confirm-offline-offline-draft-1")).toBeNull();
  });

  it("lets the same signed-in worker reject an offline draft without sending it", async () => {
    const draft: WorkerOperation = {
      ...pendingRecords(1)[0]!, id: "offline-draft-2", state: "review",
      reason: "offline-untrusted",
    };
    startWorkersMock.mockImplementation((_getScope: unknown, onChange: (items: WorkerOperation[]) => void) => {
      onChange([draft]); return vi.fn();
    });
    const user = userEvent.setup(); renderShell();
    await expectReceiptsOpenedByThemselves();
    await user.click(screen.getByTestId("worker-discard-offline-offline-draft-2"));
    await waitFor(() => expect(discardDraftMock).toHaveBeenCalledWith(
      currentRequestScope(), "offline-draft-2",
    ));
    expect(confirmDraftMock).not.toHaveBeenCalled();
    expect(toastSuccessMock).toHaveBeenCalledWith("Offline draft discarded.");
    expect(screen.queryByText("Duty 1")).toBeNull();
  });
});

describe("WorkerShell review receipt resolution", () => {
  function showReviewReceipt(): WorkerOperation {
    const record: WorkerOperation = {
      ...pendingRecords(1)[0]!,
      id: "review-receipt-1",
      state: "review",
      reason: "conflict",
      status: 409,
      settledAt: Date.now(),
    };
    startWorkersMock.mockImplementation((_getScope: unknown, onChange: (items: WorkerOperation[]) => void) => {
      onChange([record]); return vi.fn();
    });
    return record;
  }

  it("lets the current worker retry a reviewed action without replacing its receipt", async () => {
    showReviewReceipt();
    const user = userEvent.setup(); renderShell();
    await expectReceiptsOpenedByThemselves();
    expect(screen.getByText(/Check what happened with your manager/)).toBeVisible();
    await user.click(screen.getByTestId("worker-retry-review-review-receipt-1"));
    await waitFor(() => expect(resolveReviewMock).toHaveBeenCalledWith(
      currentRequestScope(), "review-receipt-1", "retry",
    ));
    expect(toastSuccessMock).toHaveBeenCalledWith("Saved action is ready to send again.");
    expect(screen.getByTestId("worker-receipts")).toHaveTextContent("Waiting to send");
    expect(screen.queryByTestId("worker-retry-review-review-receipt-1")).toBeNull();
  });

  it("keeps the refusal's short code and the server's own words on the review receipt (frontend-02)", async () => {
    const record: WorkerOperation = {
      ...pendingRecords(1)[0]!,
      id: "review-receipt-2",
      state: "review",
      reason: "conflict",
      status: 409,
      detail: "Weaning is blocked by an active movement hold on this kid",
      settledAt: Date.now(),
    };
    startWorkersMock.mockImplementation((_getScope: unknown, onChange: (items: WorkerOperation[]) => void) => {
      onChange([record]); return vi.fn();
    });
    renderShell();
    await expectReceiptsOpenedByThemselves();
    const detail = screen.getByTestId("worker-receipt-detail-review-receipt-2");
    expect(detail).toBeVisible();
    expect(detail).toHaveTextContent(
      "E409 · Weaning is blocked by an active movement hold on this kid",
    );
    // The English words are marked as English for a Telugu screen reader.
    expect(detail.querySelector("[lang='en']")).toHaveTextContent(
      "Weaning is blocked by an active movement hold on this kid",
    );
  });

  it("requires confirmation before dismissing a review receipt", async () => {
    showReviewReceipt();
    const user = userEvent.setup(); renderShell();
    await expectReceiptsOpenedByThemselves();
    await user.click(screen.getByTestId("worker-dismiss-review-review-receipt-1"));
    const dialog = screen.getByRole("alertdialog", { name: "Dismiss this review receipt?" });
    // duties-11: the question shows the duty as the panel does (a record
    // saved with no label falls back to its number), then the sentence.
    expect(within(dialog).getByTestId("worker-dismiss-review-duty")).toHaveTextContent("Completed: Duty 1");
    expect(within(dialog).getByText(/This receipt will be removed/)).toBeVisible();
    expect(resolveReviewMock).not.toHaveBeenCalled();
    await user.click(within(dialog).getByTestId("worker-dismiss-review-cancel"));
    expect(resolveReviewMock).not.toHaveBeenCalled();

    await user.click(screen.getByTestId("worker-dismiss-review-review-receipt-1"));
    await user.click(screen.getByTestId("worker-dismiss-review-confirm"));
    await waitFor(() => expect(resolveReviewMock).toHaveBeenCalledWith(
      currentRequestScope(), "review-receipt-1", "dismiss",
    ));
    expect(toastSuccessMock).toHaveBeenCalledWith("Review receipt dismissed.");
    expect(screen.queryByText("Duty 1")).toBeNull();
  });

  it("cannot dismiss through a confirmation opened by a stale session", async () => {
    showReviewReceipt();
    const user = userEvent.setup(); renderShell();
    await expectReceiptsOpenedByThemselves();
    await user.click(screen.getByTestId("worker-dismiss-review-review-receipt-1"));
    setAccessToken("replacement-worker", 8);
    fireEvent.click(screen.getByTestId("worker-dismiss-review-confirm"));
    expect(resolveReviewMock).not.toHaveBeenCalled();
  });
});

describe("WorkerShell chrome", () => {
  it("keeps account password actions unavailable for ordinary PIN workers", async () => {
    renderShell();
    expect(await screen.findByTestId("worker-identity")).toHaveTextContent("Pin Worker");
    expect(screen.queryByTestId("worker-change-password")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Account/ })).not.toBeInTheDocument();
  });

  it("lets a password worker rotate a temporary password from a 44px header action", async () => {
    authState.user = { id: 7, email: "worker@farm.in", name: "Password Worker", must_change_password: true };
    const passwordChanges: unknown[] = [];
    server.use(http.post("/api/auth/change-password", async ({ request }) => {
      passwordChanges.push(await request.json());
      return HttpResponse.json({ access_token: "rotated-worker-token" });
    }));
    const user = userEvent.setup();
    renderShell();
    const trigger = await screen.findByTestId("worker-change-password");
    expect(trigger).toHaveAccessibleName("Change password");
    expect(trigger).toHaveStyle({ minHeight: "44px" });
    await user.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "Account & password" });
    expect(within(dialog).queryByRole("button", { name: /export|delete account|enable two-factor/i })).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Current password for password change"), "temporary-password");
    await user.type(within(dialog).getByLabelText("New password"), "replacement-password");
    await user.type(within(dialog).getByLabelText("Confirm new password"), "replacement-password");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    await waitFor(() => expect(passwordChanges).toEqual([{
      current_password: "temporary-password", new_password: "replacement-password",
    }]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(signOutMock).not.toHaveBeenCalled();
  });

  it("renders the farm, the worker's identity and the board", async () => {
    // Through the default export (the layout Next mounts), not WorkerShell
    // directly, so the wrapper itself is exercised too.
    renderWithProviders(<WorkerLayout>{<p>duty board</p>}</WorkerLayout>, createTestQueryClient());

    expect(await screen.findByText("Tablet Farm")).toBeInTheDocument();
    expect(screen.getByTestId("worker-identity")).toHaveTextContent("Pin Worker");
    expect(screen.getByText("duty board")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "EN" })).toHaveClass("h-11");
    expect(screen.getByRole("button", { name: "తెలుగు" })).toHaveClass("h-11");
  });

  it("starts the drain workers scoped to the signed-in worker and farm", async () => {
    renderShell();

    await screen.findByTestId("end-shift");
    expect(startWorkersMock).toHaveBeenCalled();
    // The third argument is the live-session probe: a slow drain that
    // outlives its login stops instead of replaying under the next actor
    // (2026-10-02 audit) — so the shell must hand over its scopes reader.
    const probe = startWorkersMock.mock.calls[0]?.[0] as () => unknown;
    expect(probe()).toMatchObject({ actorScope: "7", farmScope: "3" });
    setAccessToken("replacement-worker", 8);
    expect(probe()).toBeNull();
  });

  it("keeps pending-duty replay gated until required password rotation finishes", async () => {
    authState.user = { id: 7, email: "worker@farm.in", name: "Password Worker", must_change_password: true };
    const view = renderShell();
    await screen.findByTestId("worker-change-password");
    const lockedGate = startWorkersMock.mock.calls.at(-1)?.[3] as () => boolean;
    expect(lockedGate()).toBe(false);
    authState.user = { ...authState.user, must_change_password: false };
    view.rerender(<WorkerShell><p>duty board</p></WorkerShell>);
    await waitFor(() => {
      const releasedGate = startWorkersMock.mock.calls.at(-1)?.[3] as () => boolean;
      expect(releasedGate()).toBe(true);
    });
  });

  it("shows the queue-depth badge only while records wait to send", async () => {
    queueDepthMock.mockReturnValue(2);
    renderShell();

    expect(await screen.findByTestId("worker-queue-depth")).toHaveTextContent(
      "2 saved — will send when online",
    );
  });

  it("counts the badge with the same scope filter the drain uses", async () => {
    // A foreign actor's or farm's residue must not inflate the badge (or the
    // end-shift confirm, which reads the same depth): the shell passes the
    // session scopes into the outbox read and subscription instead of
    // counting the whole store.
    queueDepthMock.mockReturnValue(1);
    renderShell();

    await screen.findByTestId("end-shift");
    expect(queueDepthMock).toHaveBeenCalledWith({
      actorScope: "7",
      farmScope: "3",
    });
    expect(await screen.findByTestId("worker-queue-depth")).toHaveTextContent(
      "1 saved — will send when online",
    );
  });

  it("shows the offline badge from first paint when the tablet is offline", async () => {
    const onLine = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    try {
      renderShell();
      expect(await screen.findByText("Offline")).toBeInTheDocument();
    } finally {
      onLine.mockRestore();
    }
  });

  it("flips the offline badge on the browser's offline/online events", async () => {
    renderShell();
    await screen.findByTestId("end-shift");
    expect(screen.queryByText("Offline")).not.toBeInTheDocument();

    fireEvent(window, new Event("offline"));
    expect(await screen.findByText("Offline")).toBeInTheDocument();
    fireEvent(window, new Event("online"));
    await waitFor(() => expect(screen.queryByText("Offline")).not.toBeInTheDocument());
  });

  // ui-bug-02-fu D2: on the duty board (/worker) the board shows this failure
  // in place of the duties; the header keeps it on every other worker page.
  it("surfaces a permissions failure instead of a silent header", async () => {
    navState.pathname = "/worker/elsewhere";
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ detail: "permissions unavailable" }, { status: 503 }),
      ),
    );
    renderShell();

    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
  });

  it("makes the permissions failure an error state whose Retry reloads permissions (ui-bug-02)", async () => {
    navState.pathname = "/worker/elsewhere";
    let available = false;
    let readsAfterRetry = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        if (!available) {
          return HttpResponse.json({ detail: "permissions unavailable" }, { status: 503 });
        }
        readsAfterRetry += 1;
        return HttpResponse.json({ is_owner: false, permissions: ["tasks.view", "tasks.complete"] });
      }),
    );
    const user = userEvent.setup();
    renderShell();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    available = true;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(readsAfterRetry).toBeGreaterThan(0);
  });

  it("leaves a permissions failure on the duty board to the board, so it shows once (ui-bug-02-fu)", async () => {
    let reads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        reads += 1;
        return HttpResponse.json({ detail: "permissions unavailable" }, { status: 503 });
      }),
    );
    renderShell();

    await screen.findByTestId("end-shift");
    await waitFor(() => expect(reads).toBeGreaterThan(0));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps the header's permissions failure on the board's change-password screen (ui-bug-02-fu)", async () => {
    authState.user = { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: true };
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ detail: "permissions unavailable" }, { status: 503 }),
      ),
    );
    renderShell();

    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
  });

  it("marks the document as the worker touch surface only while mounted (ui-bug-02)", async () => {
    // globals.css sizes the toast close button to 44px off this attribute:
    // the root Toaster renders outside the worker tree.
    const view = renderShell();
    await screen.findByTestId("end-shift");
    expect(document.documentElement).toHaveAttribute("data-surface", "worker");
    view.unmount();
    expect(document.documentElement).not.toHaveAttribute("data-surface");
  });

  it("gives End shift the worker surface's ≥44px touch floor (W9)", async () => {
    // The default Button height is h-9 (36px), below the documented ≥44px
    // worker-surface floor; jsdom does not apply Tailwind, so pin the class
    // that produces the size (2026-09-28 audit, W9).
    renderShell();

    expect(await screen.findByTestId("end-shift")).toHaveClass("h-11");
  });
});

describe("WorkerShell end shift", () => {
  it("an old confirmation cannot end a new worker's session", async () => {
    const user = userEvent.setup();
    queueDepthMock.mockReturnValue(1);
    renderShell();
    await user.click(await screen.findByTestId("end-shift"));
    const confirm = await screen.findByTestId("end-shift-confirm");
    setAccessToken("new-worker-token", 8);
    fireEvent.click(confirm);
    expect(signOutMock).not.toHaveBeenCalled();
  });
  it("reads the current committed queue at click time even when the badge was empty", async () => {
    const user = userEvent.setup();
    renderShell();
    await screen.findByTestId("end-shift");
    expect(screen.queryByTestId("worker-queue-depth")).not.toBeInTheDocument();
    queueDepthMock.mockReturnValue(1);
    await user.click(screen.getByTestId("end-shift"));
    expect(await screen.findByText("Unsent duties")).toBeInTheDocument();
    expect(signOutMock).not.toHaveBeenCalled();
  });
  it("preserves queued writes, signs out and returns to the PIN pad", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    // Shared-device handover: the departing worker's queued writes must not
    // leak into the next session, and the tablet goes back to the PIN pad
    // (never the manager's /login form).
    await waitFor(() => expect(signOutMock).toHaveBeenCalled());
    expect(replaceMock).toHaveBeenCalledWith("/worker/login");
  });

  it("reads committed outbox records before ending the shift", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    await waitFor(() => expect(signOutMock).toHaveBeenCalled());
    expect(readOutboxMock).toHaveBeenCalledWith(currentRequestScope());
  });

  it("explains retained pending work before handover", async () => {
    const user = userEvent.setup();
    queueDepthMock.mockReturnValue(2);
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    // The confirm opens with the queued count; nothing is wiped or signed
    // out until the worker explicitly confirms handover.
    expect(await screen.findByText("Unsent duties")).toBeInTheDocument();
    expect(
      screen.getByText("2 saved duties have not been sent yet. They will stay on this tablet for you to send or review after signing in again."),
    ).toBeInTheDocument();
    expect(signOutMock).not.toHaveBeenCalled();

    await user.click(await screen.findByTestId("end-shift-confirm"));

    await waitFor(() => expect(signOutMock).toHaveBeenCalled());
    expect(replaceMock).toHaveBeenCalledWith("/worker/login");
  });

  it("keeps the queue and session when the worker cancels handover", async () => {
    const user = userEvent.setup();
    queueDepthMock.mockReturnValue(1);
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    // Singular copy for exactly one queued record (L7).
    expect(
      await screen.findByText("1 saved duty has not been sent yet. It will stay on this tablet for you to send or review after signing in again."),
    ).toBeInTheDocument();
    await user.click(await screen.findByTestId("end-shift-cancel"));

    await waitFor(() =>
      expect(screen.queryByText("Unsent duties")).not.toBeInTheDocument(),
    );
    expect(signOutMock).not.toHaveBeenCalled();
  });
});

// security-10 (fe-worker-offline-5): End shift reads the tablet's saved duties
// only to say how many are unsent. A tablet whose outbox cannot be read
// (blocked site data, a damaged store, an aborted legacy import) used to
// answer with 'Too many saved duties' and leave the worker signed in for the
// next person. Signing out deletes nothing, so it must never depend on that
// read: a failed read, or one that has not answered in five seconds, asks with
// the 'could not check' question instead.
describe("WorkerShell end shift when the tablet cannot read its saved duties (security-10)", () => {
  const UNKNOWN_TITLE = "End shift?";
  const UNKNOWN =
    "This tablet could not check its saved duties. Ending the shift will not delete any duties saved on this tablet.";
  const UNREADABLE =
    "This tablet could not read its saved duties, so it cannot send them right now. If this keeps happening, tell the manager.";
  const QUEUE_FULL = "Too many saved duties — reconnect before saving more.";

  beforeEach(() => {
    readOutboxMock.mockReset().mockRejectedValue(new OutboxStorageError());
  });

  it("asks with the 'could not check' question instead of refusing, and waits for the worker", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    const dialog = await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE });
    expect(dialog).toHaveTextContent(UNKNOWN);
    // No made-up count, and never the full-queue words.
    expect(dialog).not.toHaveTextContent(/not been sent yet|Unsent duties/);
    expect(within(dialog).getByTestId("end-shift-confirm")).toHaveTextContent("Keep duties and end shift");
    expect(screen.queryByText(QUEUE_FULL)).not.toBeInTheDocument();
    // The question says it; no toast on top of it.
    expect(toastErrorMock).not.toHaveBeenCalled();
    expect(signOutMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();
  });

  it("confirming ends the shift: signs out and returns to the PIN pad, without reading the outbox again", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    await user.click(await screen.findByTestId("end-shift-confirm"));

    await waitFor(() => expect(signOutMock).toHaveBeenCalledTimes(1));
    expect(replaceMock).toHaveBeenCalledWith("/worker/login");
    expect(readOutboxMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("cancelling keeps the worker signed in, and End shift asks again", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    await user.click(await screen.findByTestId("end-shift-cancel"));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(signOutMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();
    expect(screen.getByTestId("worker-identity")).toHaveTextContent("Pin Worker");

    await user.click(screen.getByTestId("end-shift"));
    expect(await screen.findByRole("alertdialog", { name: UNKNOWN_TITLE })).toHaveTextContent(UNKNOWN);
    expect(signOutMock).not.toHaveBeenCalled();
  });

  it("says in the shell's alert that the saved duties could not be read, never that the queue is full", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    await user.click(await screen.findByTestId("end-shift-cancel"));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(UNREADABLE);
    expect(alert).not.toHaveTextContent(QUEUE_FULL);
  });

  it("says the same when the background read of the saved duties fails", async () => {
    startWorkersMock.mockImplementation((_getScope: unknown, _onChange: unknown, onError: () => void) => {
      onError();
      return vi.fn();
    });
    renderShell();

    expect(await screen.findByRole("alert")).toHaveTextContent(UNREADABLE);
    expect(screen.queryByText(QUEUE_FULL)).not.toBeInTheDocument();
  });

  it("keeps a readable queue's count question: an unknown count is only for a failed read", async () => {
    readOutboxMock.mockReset().mockImplementation(async () => pendingRecords(2));
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    const dialog = await screen.findByRole("alertdialog", { name: "Unsent duties" });
    expect(dialog).toHaveTextContent("2 saved duties have not been sent yet.");
    expect(dialog).not.toHaveTextContent(UNKNOWN);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("an old 'could not check' question cannot end a new worker's session", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    const confirm = await screen.findByTestId("end-shift-confirm");
    setAccessToken("new-worker-token", 8);
    fireEvent.click(confirm);

    expect(signOutMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();
  });

  it("an old 'could not check' question cannot end the shift after the farm changed under it", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    const confirm = await screen.findByTestId("end-shift-confirm");
    // Same worker, the farm left and came back: a new farm epoch.
    setCurrentFarmId("4"); setCurrentFarmId("3");
    fireEvent.click(confirm);

    expect(signOutMock).not.toHaveBeenCalled();
  });

  it("a read that never answers still lets the worker end the shift, after five seconds", async () => {
    readOutboxMock.mockReset().mockImplementation(() => new Promise<WorkerOperation[]>(() => {}));
    renderShell();
    const endShift = await screen.findByTestId("end-shift");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fireEvent.click(endShift);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(4_000);
      });
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_000);
      });
      const dialog = screen.getByRole("alertdialog", { name: UNKNOWN_TITLE });
      expect(dialog).toHaveTextContent(UNKNOWN);
      // A slow read is not a failed one: no alert says the store failed.
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(signOutMock).not.toHaveBeenCalled();

      fireEvent.click(within(dialog).getByTestId("end-shift-confirm"));
      expect(signOutMock).toHaveBeenCalledTimes(1);
      expect(replaceMock).toHaveBeenCalledWith("/worker/login");
    } finally {
      vi.useRealTimers();
    }
  });

  it("a read that answers in time keeps its count after the wait has passed", async () => {
    readOutboxMock.mockReset().mockImplementation(async () => pendingRecords(1));
    renderShell();
    const endShift = await screen.findByTestId("end-shift");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fireEvent.click(endShift);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.getByRole("alertdialog", { name: "Unsent duties" })).toHaveTextContent(
        "1 saved duty has not been sent yet.",
      );

      await act(async () => {
        await vi.advanceTimersByTimeAsync(6_000);
      });
      const dialog = screen.getByRole("alertdialog", { name: "Unsent duties" });
      expect(dialog).toHaveTextContent("1 saved duty has not been sent yet.");
      expect(dialog).not.toHaveTextContent(UNKNOWN);
      expect(signOutMock).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("an empty queue read in time still ends the shift at once, with no question", async () => {
    readOutboxMock.mockReset().mockImplementation(async () => []);
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    await waitFor(() => expect(signOutMock).toHaveBeenCalledTimes(1));
    expect(replaceMock).toHaveBeenCalledWith("/worker/login");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("a read that fails after handover asks nothing of the next worker and raises no alert", async () => {
    let fail!: (error: Error) => void;
    readOutboxMock.mockReset().mockImplementation(
      () => new Promise<WorkerOperation[]>((_resolve, reject) => { fail = reject; }),
    );
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    expect(readOutboxMock).toHaveBeenCalledTimes(1);
    setAccessToken("replacement-worker", 8);
    await act(async () => {
      fail(new OutboxStorageError());
      await settle();
    });

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(toastErrorMock).not.toHaveBeenCalled();
    expect(signOutMock).not.toHaveBeenCalled();
  });
});

describe("WorkerShell language default", () => {
  function renderShellWithLanguage() {
    return renderWithProviders(
      <LanguageProvider>
        <WorkerShell>{null}</WorkerShell>
      </LanguageProvider>,
      createTestQueryClient(),
    );
  }

  it("defaults to Telugu on first mount when no language was ever chosen", async () => {
    renderShellWithLanguage();

    // Telugu-first: field workers are the primary audience of this surface.
    await waitFor(() =>
      expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("te"),
    );
    await waitFor(() => expect(document.documentElement.lang).toBe("te"));
  });

  it("keeps a manager's explicit language choice", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderShellWithLanguage();

    await screen.findByTestId("end-shift");
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("en");
    expect(document.documentElement.lang).toBe("en");
  });
});

describe("WorkerShell session gate", () => {
  it.each(["/worker/login", "/worker/offline"])("keeps %s children mounted across session transitions without worker chrome", async (pathname) => {
    navState.pathname = pathname;
    authState.user = null;
    const children = <label>Setup continuity<input defaultValue="manager@farm.in" /></label>;
    const view = renderShell(children);
    const input = await screen.findByLabelText("Setup continuity");
    authState.user = { id: 7, email: "manager@farm.in", name: "Manager" };
    view.rerender(<WorkerShell>{children}</WorkerShell>);
    expect(screen.getByLabelText("Setup continuity")).toBe(input);
    expect(input).toHaveValue("manager@farm.in");
    expect(screen.queryByTestId("worker-identity")).not.toBeInTheDocument();
    expect(screen.queryByTestId("end-shift")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "EN" })).toHaveClass("h-11");
    expect(screen.getByRole("button", { name: "తెలుగు" })).toHaveClass("h-11");
    expect(signOutMock).not.toHaveBeenCalled();
  });

  it("sends a signed-out session to the /worker/login PIN pad (W1)", async () => {
    authState.user = null;
    authState.farmId = null;
    renderShell();

    // PIN-only workers hold no password, so the gate aims at the PIN pad,
    // never the manager's email/password form (2026-09-28 audit, W1).
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/worker/login"));
    // The login page renders inside the shell too — the chrome just hides.
    expect(screen.getByText("duty board")).toBeInTheDocument();
    expect(screen.queryByTestId("end-shift")).not.toBeInTheDocument();
  });

  it("does not redirect away from /worker/login itself", async () => {
    authState.user = null;
    authState.farmId = null;
    navState.pathname = "/worker/login";
    renderShell();

    await screen.findByText("duty board");
    expect(replaceMock).not.toHaveBeenCalled();
  });

  it("holds the gate while the session bootstrap is pending", async () => {
    authState.loading = true;
    renderShell();

    expect(await screen.findByRole("status")).toHaveTextContent("Loading…");
    expect(replaceMock).not.toHaveBeenCalled();
  });
});

describe("WorkerShell pending sign-out notice (security-07)", () => {
  const MARKER = "herdly.pendingRevocation.v1";

  beforeEach(() => {
    // The real AuthProvider under the mocked hook tries the revocation once;
    // the server is down, so the sign-out stays pending.
    server.use(http.post("/api/auth/logout", () => HttpResponse.json({ detail: "Unavailable" }, { status: 503 })));
  });

  it("tells the signed-out tablet its End shift will finish once it is back online", async () => {
    authState.user = null;
    authState.farmId = null;
    navState.pathname = "/worker/login";
    window.localStorage.setItem(MARKER, JSON.stringify({ userId: 7, at: Date.now(), id: "end-shift" }));
    renderShell(<p>PIN pad</p>);

    const notice = await screen.findByTestId("worker-pending-revocation");
    expect(notice).toHaveTextContent("Sign-out will finish when the tablet is back online.");
    expect(notice).toHaveAttribute("role", "status");
    expect(screen.getByText("PIN pad")).toBeInTheDocument();
  });

  it("clears the notice once the revocation is no longer pending", async () => {
    authState.user = null;
    authState.farmId = null;
    navState.pathname = "/worker/login";
    window.localStorage.setItem(MARKER, JSON.stringify({ userId: 7, at: Date.now(), id: "end-shift" }));
    renderShell(<p>PIN pad</p>);
    await screen.findByTestId("worker-pending-revocation");

    server.use(http.post("/api/auth/logout", () => new HttpResponse(null, { status: 204 })));
    window.dispatchEvent(new Event("online"));
    await waitFor(() => expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument());
    expect(window.localStorage.getItem(MARKER)).toBeNull();
  });

  it("shows nothing when no sign-out is pending", async () => {
    authState.user = null;
    authState.farmId = null;
    navState.pathname = "/worker/login";
    renderShell(<p>PIN pad</p>);
    await screen.findByText("PIN pad");
    await settle();
    expect(screen.queryByTestId("worker-pending-revocation")).not.toBeInTheDocument();
  });
});

describe("WorkerShell service worker", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { register: swRegisterMock } });
  });

  it("registers this build's /sw.js?build=<id> and forces an update check on every mount (H1, duties-12)", async () => {
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", "4f0c2a7e-build-one");
    renderShell();

    await screen.findByTestId("end-shift");
    expect(swRegisterMock).toHaveBeenCalledWith("/sw.js?build=4f0c2a7e-build-one");
    // The browser otherwise throttles sw.js revalidation to ~once per 24h,
    // which pinned tablets to their install-time build (2026-09-28 audit, H1).
    await waitFor(() => expect(swRegistration.update).toHaveBeenCalled());
  });

  it("registers a new script URL for each deployment, so the browser installs a new worker (duties-12)", async () => {
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", "build-one");
    const first = renderShell();
    await screen.findByTestId("end-shift");
    first.unmount();
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", "build-two");
    renderShell();
    await screen.findByTestId("end-shift");
    expect(swRegisterMock.mock.calls.map(([url]) => url)).toEqual([
      "/sw.js?build=build-one",
      "/sw.js?build=build-two",
    ]);
  });

  it.each([
    ["with URL-reserved characters", "a b&c/d?e", "/sw.js?build=a%20b%26c%2Fd%3Fe"],
    ["missing (a build without the compiled id)", undefined, "/sw.js?build=development"],
  ])("registers a well-formed URL when the build id is %s", async (_case, buildId, url) => {
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", buildId);
    renderShell();
    await screen.findByTestId("end-shift");
    expect(swRegisterMock).toHaveBeenCalledWith(url);
  });

  it("fetches this build's Telugu catalog through the tablet's worker even while the tablet shows English (duties-12)", async () => {
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: {
      register: swRegisterMock, controller: {},
    } });
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderShell();
    await screen.findByTestId("end-shift");
    expect(catalogLoadMock).toHaveBeenCalledWith("te");
  });

  it("leaves the Telugu catalog alone on a page no service worker serves", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderShell();
    await screen.findByTestId("end-shift");
    await settle();
    expect(catalogLoadMock).not.toHaveBeenCalled();
  });

  it("warms only loaded same-origin static resources after the first worker is ready", async () => {
    const postMessage = vi.fn();
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: {
      register: swRegisterMock, ready: Promise.resolve({ active: { postMessage } }),
    } });
    const entries = vi.spyOn(performance, "getEntriesByType").mockReturnValue([
      { name: `${window.location.origin}/_next/static/te.js` },
      { name: `${window.location.origin}/api/auth/me` },
      { name: "https://foreign.example/_next/static/not-ours.js" },
    ] as PerformanceEntry[]);
    try {
      renderShell();
      await waitFor(() => expect(postMessage).toHaveBeenCalledWith({
        type: "CACHE_RUNTIME_ASSETS", assets: [`${window.location.origin}/_next/static/te.js`],
      }));
    } finally { entries.mockRestore(); }
  });

  it("keeps running when the update check fails (offline tablet)", async () => {
    swRegistration.update.mockRejectedValueOnce(new Error("offline"));
    renderShell();

    await screen.findByTestId("end-shift");
    await waitFor(() => expect(swRegistration.update).toHaveBeenCalled());
    expect(screen.getByTestId("end-shift")).toBeInTheDocument();
  });
});

/**
 * duties-12, end to end: the shell's own registration runs against a model of the
 * browser (src/test/service-worker-host.ts) that executes public/sw.js. A deployment
 * reaches the tablet as it does in the field: a page of the new build opens and its
 * shell registers, or a navigation is answered by the new build.
 */
describe("WorkerShell service worker across deployments (duties-12)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { register: swRegisterMock } });
  });

  function tablet(site: ReturnType<typeof deploymentServer>): ServiceWorkerHost {
    const host = createServiceWorkerHost({ fetchImpl: site.fetch });
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: host.container });
    return host;
  }

  /** A page of `build` opens and its shell registers the worker, as in the field. */
  async function openShellPage(host: ServiceWorkerHost, build: string) {
    vi.stubEnv("NEXT_PUBLIC_HERDLY_BUILD_ID", build);
    const page = renderShell();
    await screen.findByTestId("end-shift");
    await host.idle();
    page.unmount();
  }

  it("a page of the new build reinstalls the tablet's worker, replacing the offline sign-in and saved-shift pages", async () => {
    const site = deploymentServer("one");
    const host = tablet(site);
    await openShellPage(host, "one");
    site.deploy("two");
    await openShellPage(host, "two");
    expect(host.activeScriptUrl()).toBe(`${SW_ORIGIN}/sw.js?build=two`);
    for (const path of ["/worker", "/worker/login", "/worker/offline"]) {
      expect(pageBuild(await host.cachedText(path))).toBe("two");
    }
  });

  it("keeps the offline pages' Telugu catalog through deployments that change it", async () => {
    const site = deploymentServer("one");
    const host = tablet(site);
    await openShellPage(host, "one");
    // The Telugu-first board loads its catalog lazily.
    await host.request("/_next/static/te-one.js");
    await host.idle();
    for (const build of ["two", "three"]) {
      site.deploy(build);
      // The board opens with signal: the new build answers, its shell
      // registers that build's worker, and the page loads its catalog.
      await host.navigate("/worker");
      await host.idle();
      await openShellPage(host, build);
      await host.request(`/_next/static/te-${build}.js`);
      await host.idle();
    }
    site.setOnline(false);
    // Before duties-12 these opened at build one with te-one pruned, on the
    // 'Language could not load' screen.
    for (const path of ["/worker/login", "/worker/offline"]) {
      const build = pageBuild(await (await host.navigate(path)).text());
      expect(build).toBe("three");
      const catalog = await host.request(`/_next/static/te-${build}.js`).catch(() => Response.error());
      expect(catalog.ok).toBe(true);
    }
  });
});

describe("tablet farm pin storage", () => {
  it("reads a pinned farm id and rejects missing, corrupt or non-positive values", () => {
    expect(readTabletFarmId()).toBeNull();
    window.localStorage.setItem(TABLET_FARM_STORAGE_KEY, "3");
    expect(readTabletFarmId()).toBe(3);
    window.localStorage.setItem(TABLET_FARM_STORAGE_KEY, "not-a-number");
    expect(readTabletFarmId()).toBeNull();
    window.localStorage.setItem(TABLET_FARM_STORAGE_KEY, "-2");
    expect(readTabletFarmId()).toBeNull();
  });

  it("a blocked store reads as unpinned and never throws on write", () => {
    const getter = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("storage blocked");
    });
    try {
      expect(readTabletFarmId()).toBeNull();
    } finally {
      getter.mockRestore();
    }
    const setter = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("storage blocked");
    });
    try {
      expect(() => writeTabletFarmId(3)).not.toThrow();
    } finally {
      setter.mockRestore();
    }
  });
});
