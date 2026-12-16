/**
 * security-10 (fe-worker-offline-5), independent tester's cases for the worker
 * shell, with the session and the outbox boundary mocked.
 *
 * End shift reads the tablet's saved duties only to say how many are unsent;
 * ending the shift must never depend on that read. These cases try to break
 * that from the shell's side: every shape a failed read can take (a storage
 * error, a browser DOMException, a rejection with no error at all, a read that
 * throws before it starts, an answer that is not a list), the edges of the
 * five-second wait, every way a worker can close the question, what the
 * shell's red line says and when it goes away, the scope fence, and the
 * Telugu tablet.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { OutboxStorageError, type WorkerOperation } from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import { WorkerShell } from "./layout";

const {
  replaceMock,
  signOutMock,
  authState,
  startWorkersMock,
  readOutboxMock,
  readQuarantineMock,
  toastErrorMock,
} = vi.hoisted(() => ({
  replaceMock: vi.fn(),
  signOutMock: vi.fn<() => Promise<void>>(() => Promise.resolve()),
  authState: {
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker" } as { id: number; email: string; name: string | null },
    farmId: 3,
  },
  startWorkersMock: vi.fn(),
  readOutboxMock: vi.fn(),
  readQuarantineMock: vi.fn(),
  toastErrorMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/worker",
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
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: () => [],
  }),
}));

vi.mock("@/lib/worker-outbox", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  startWorkerOutbox: startWorkersMock,
  readWorkerOutbox: readOutboxMock,
  readLegacyQueueQuarantine: readQuarantineMock,
}));

vi.mock("@/lib/toast", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/toast")>();
  return { ...original, toast: { ...original.toast, error: toastErrorMock } };
});

const EN = en;
const TE = te as Readonly<Partial<Record<keyof typeof en, string>>>;
const QUEUE_FULL_EN = EN["worker.queueFull"];
const QUEUE_FULL_TE = TE["worker.queueFull"]!;
/** Any digit, ASCII or Telugu: the 'could not check' question has no count. */
const ANY_DIGIT = /[0-9౦-౯]/;

function record(index: number, state: WorkerOperation["state"]): WorkerOperation {
  return {
    id: `op-${index}`, path: `/api/tasks/${index + 1}/complete`, method: "POST", body: null,
    idempotencyKey: `key-${index}`, queuedAt: Date.UTC(2026, 11, 16, 6, index), state,
    sequence: index + 1, actorScope: "7", farmScope: "3",
  };
}

/** What the shell's background read shows when the session starts. */
let shown: WorkerOperation[] = [];
let backgroundChange: ((records: WorkerOperation[]) => void) | null = null;
let backgroundError: (() => void) | null = null;

beforeEach(() => {
  setAccessToken("worker-token", 7);
  setCurrentFarmId("3");
  // The real AuthProvider under renderWithProviders re-establishes the same
  // worker on the same farm, so its bootstrap leaves the request scope alone.
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-token",
      user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
  );
  authState.user = { id: 7, email: "pin@farm.in", name: "Pin Worker" };
  authState.farmId = 3;
  shown = [];
  backgroundChange = null;
  backgroundError = null;
  replaceMock.mockClear();
  signOutMock.mockClear();
  toastErrorMock.mockClear();
  startWorkersMock.mockReset().mockImplementation(
    (_getScope: unknown, onChange: (records: WorkerOperation[]) => void, onError: () => void) => {
      backgroundChange = onChange;
      backgroundError = onError;
      onChange(shown);
      return vi.fn();
    },
  );
  readOutboxMock.mockReset().mockRejectedValue(new OutboxStorageError());
  readQuarantineMock.mockReset().mockResolvedValue([]);
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
});

function renderShell() {
  return renderWithProviders(<WorkerShell><p>duty board</p></WorkerShell>, createTestQueryClient());
}

function renderTeluguShell() {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerShell><p>duty board</p></WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** The question a failed or unanswered read must open, in English. */
function expectCouldNotCheckQuestion(dialog: HTMLElement) {
  expect(dialog).toHaveTextContent(EN["worker.endShiftConfirm.description_unknown"]);
  expect(dialog).not.toHaveTextContent(EN["worker.endShiftConfirm.title"]);
  expect(dialog).not.toHaveTextContent(/not been sent yet/);
  expect(dialog).not.toHaveTextContent(QUEUE_FULL_EN);
  expect(dialog.textContent ?? "").not.toMatch(ANY_DIGIT);
  expect(within(dialog).getByTestId("end-shift-confirm")).toHaveTextContent(EN["worker.endShiftConfirm.confirm"]);
  expect(within(dialog).getByTestId("end-shift-cancel")).toHaveTextContent(EN["common.cancel"]);
}

describe("End shift when the saved duties cannot be read, whatever the failure looks like (security-10)", () => {
  it.each<[string, () => void]>([
    ["the outbox's own storage error", () => readOutboxMock.mockRejectedValue(new OutboxStorageError())],
    [
      "a browser IndexedDB error (UnknownError: backing store)",
      () => readOutboxMock.mockRejectedValue(new DOMException("Internal error opening backing store", "UnknownError")),
    ],
    [
      "a quota error from a full disk",
      () => readOutboxMock.mockRejectedValue(new DOMException("The quota has been exceeded.", "QuotaExceededError")),
    ],
    ["a rejection that carries no error at all", () => readOutboxMock.mockRejectedValue(undefined)],
    [
      "a read that throws before it returns a promise",
      () => readOutboxMock.mockImplementation(() => {
        throw new TypeError("indexedDB.open is not a function");
      }),
    ],
    ["an answer that is not a list", () => readOutboxMock.mockResolvedValue(undefined)],
    ["a list holding a missing record", () => readOutboxMock.mockResolvedValue([null])],
  ])("%s: asks the 'could not check' question, then confirming signs the worker out", async (_name, breakRead) => {
    breakRead();
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    const dialog = await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] });
    expectCouldNotCheckQuestion(dialog);
    // The shell's red line names the failed read, never a full queue, and no
    // toast repeats either sentence. (The open modal hides the page behind it
    // from the accessibility tree, so the line is looked up with hidden.)
    expect(screen.getByRole("alert", { hidden: true })).toHaveTextContent(EN["worker.outboxUnreadable"]);
    expect(screen.queryByText(QUEUE_FULL_EN)).not.toBeInTheDocument();
    expect(toastErrorMock).not.toHaveBeenCalled();
    // Nobody is signed out until the worker answers.
    expect(signOutMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();

    await user.click(within(dialog).getByTestId("end-shift-confirm"));

    await waitFor(() => expect(signOutMock).toHaveBeenCalledTimes(1));
    expect(replaceMock).toHaveBeenCalledWith("/worker/login");
    expect(readOutboxMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it.each<[string, (user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) => Promise<void>]>([
    ["Escape", async (user) => {
      await user.keyboard("{Escape}");
    }],
    ["the dialog's close button", async (user, dialog) => {
      await user.click(within(dialog).getByRole("button", { name: EN["common.close"] }));
    }],
  ])("closing the question with %s keeps the worker signed in, and End shift asks again", async (_name, close) => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    await close(user, await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] }));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(signOutMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();
    expect(screen.getByTestId("worker-identity")).toHaveTextContent("Pin Worker");

    await user.click(screen.getByTestId("end-shift"));
    expectCouldNotCheckQuestion(
      await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] }),
    );
    expect(readOutboxMock).toHaveBeenCalledTimes(2);
    expect(signOutMock).not.toHaveBeenCalled();
  });

  it("a failed read never borrows the badge's count: the badge says 1 unsent, the question still says it could not check", async () => {
    shown = [record(0, "pending"), record(1, "sent"), record(2, "sent")];
    const user = userEvent.setup();
    renderShell();

    expect(await screen.findByTestId("worker-queue-depth")).toBeInTheDocument();
    await user.click(screen.getByTestId("end-shift"));

    expectCouldNotCheckQuestion(
      await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] }),
    );
    await user.click(screen.getByTestId("end-shift-cancel"));

    // The receipts the worker could already see stay listed under the alert.
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(screen.getByRole("alert")).toHaveTextContent(EN["worker.outboxUnreadable"]);
    expect(within(screen.getByTestId("worker-receipts")).getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByTestId("worker-queue-depth")).toBeInTheDocument();
  });

  it("the red line goes away once the next background read succeeds", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    await user.click(await screen.findByTestId("end-shift-cancel"));
    expect(await screen.findByRole("alert")).toHaveTextContent(EN["worker.outboxUnreadable"]);

    act(() => backgroundChange?.([record(0, "pending")]));

    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.getByTestId("worker-queue-depth")).toBeInTheDocument();
  });

  it("a background read that fails says the saved duties could not be read, not that the queue is full", async () => {
    renderShell();
    await screen.findByTestId("end-shift");

    act(() => backgroundError?.());

    expect(await screen.findByRole("alert")).toHaveTextContent(EN["worker.outboxUnreadable"]);
    expect(screen.queryByText(QUEUE_FULL_EN)).not.toBeInTheDocument();
  });

  it("a failed download of the receipts says the saved duties could not be read, not that the queue is full", async () => {
    shown = [record(0, "pending")];
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByText(EN["worker.receipts.title"]));
    await user.click(screen.getByRole("button", { name: EN["worker.receipts.export"] }));

    expect(await screen.findByRole("alert")).toHaveTextContent(EN["worker.outboxUnreadable"]);
    expect(screen.queryByText(QUEUE_FULL_EN)).not.toBeInTheDocument();
    expect(signOutMock).not.toHaveBeenCalled();
  });

  it("an open question closes when the farm changes under it, and End shift then asks for the new farm", async () => {
    const user = userEvent.setup();
    const view = renderShell();

    await user.click(await screen.findByTestId("end-shift"));
    await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] });

    setCurrentFarmId("5");
    authState.farmId = 5;
    view.rerender(<WorkerShell><p>duty board</p></WorkerShell>);

    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    // The red line belonged to the old farm's read.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(signOutMock).not.toHaveBeenCalled();

    await user.click(screen.getByTestId("end-shift"));
    expectCouldNotCheckQuestion(
      await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] }),
    );
    expect(readOutboxMock).toHaveBeenLastCalledWith(expect.objectContaining({ actorScope: "7", farmScope: "5" }));
    await user.click(screen.getByTestId("end-shift-confirm"));
    await waitFor(() => expect(signOutMock).toHaveBeenCalledTimes(1));
  });

  it("a double tap on End shift asks one question and signs the worker out once", async () => {
    renderShell();
    const endShift = await screen.findByTestId("end-shift");

    fireEvent.click(endShift);
    fireEvent.click(endShift);

    const dialog = await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] });
    expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
    fireEvent.click(within(dialog).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(signOutMock).toHaveBeenCalledTimes(1));
    // Both reads had answered before the question opened: nothing asks again.
    await act(async () => {
      await settle();
    });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(signOutMock).toHaveBeenCalledTimes(1);
    expect(readOutboxMock).toHaveBeenCalledTimes(2);
  });
});

describe("the readable queue keeps its count question (security-10 regression guards)", () => {
  it("a duty waiting for review counts as unsent, with the count question and its count", async () => {
    readOutboxMock.mockReset().mockResolvedValue([record(0, "review"), record(1, "sent"), record(2, "sent")]);
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    const dialog = await screen.findByRole("alertdialog", { name: EN["worker.endShiftConfirm.title"] });
    expect(dialog).toHaveTextContent(EN["worker.endShiftConfirm.description_one"].replace("{count}", "1"));
    expect(dialog).not.toHaveTextContent(EN["worker.endShiftConfirm.description_unknown"]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(signOutMock).not.toHaveBeenCalled();
  });

  it("only accepted receipts: ends the shift at once with no question", async () => {
    readOutboxMock.mockReset().mockResolvedValue([record(0, "sent"), record(1, "sent")]);
    const user = userEvent.setup();
    renderShell();

    await user.click(await screen.findByTestId("end-shift"));

    await waitFor(() => expect(signOutMock).toHaveBeenCalledTimes(1));
    expect(replaceMock).toHaveBeenCalledWith("/worker/login");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("the five-second wait for the count (security-10)", () => {
  async function tapEndShiftWithFakeTimers() {
    renderShell();
    const endShift = await screen.findByTestId("end-shift");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.click(endShift);
  }

  it("nothing is asked at 4.999 seconds; at 5 seconds the 'could not check' question opens, with no red line", async () => {
    readOutboxMock.mockReset().mockImplementation(() => new Promise<WorkerOperation[]>(() => {}));
    try {
      await tapEndShiftWithFakeTimers();
      await advance(4_999);
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
      expect(signOutMock).not.toHaveBeenCalled();

      await advance(1);
      expectCouldNotCheckQuestion(
        screen.getByRole("alertdialog", { name: EN["worker.endShiftConfirm.title_unknown"] }),
      );
      // A slow read is not a failed one.
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(toastErrorMock).not.toHaveBeenCalled();
      expect(signOutMock).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a count that arrives at 4.999 seconds is shown, and the question does not turn into 'could not check' later", async () => {
    readOutboxMock.mockReset().mockImplementation(() => new Promise<WorkerOperation[]>((resolve) => {
      setTimeout(() => resolve([record(0, "pending"), record(1, "pending"), record(2, "sent")]), 4_999);
    }));
    try {
      await tapEndShiftWithFakeTimers();
      await advance(4_999);
      const dialog = screen.getByRole("alertdialog", { name: EN["worker.endShiftConfirm.title"] });
      expect(dialog).toHaveTextContent(EN["worker.endShiftConfirm.description_many"].replace("{count}", "2"));

      await advance(10_000);
      const still = screen.getByRole("alertdialog", { name: EN["worker.endShiftConfirm.title"] });
      expect(still).toHaveTextContent(EN["worker.endShiftConfirm.description_many"].replace("{count}", "2"));
      expect(still).not.toHaveTextContent(EN["worker.endShiftConfirm.description_unknown"]);
      expect(signOutMock).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("an empty queue that answers at 4.999 seconds ends the shift once, and nothing is asked afterwards", async () => {
    readOutboxMock.mockReset().mockImplementation(() => new Promise<WorkerOperation[]>((resolve) => {
      setTimeout(() => resolve([]), 4_999);
    }));
    try {
      await tapEndShiftWithFakeTimers();
      await advance(4_999);
      expect(signOutMock).toHaveBeenCalledTimes(1);
      expect(replaceMock).toHaveBeenCalledWith("/worker/login");

      await advance(10_000);
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
      expect(signOutMock).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("unsent duties counted after the question opened never end the shift by themselves", async () => {
    readOutboxMock.mockReset().mockImplementation(() => new Promise<WorkerOperation[]>((resolve) => {
      setTimeout(() => resolve([record(0, "pending")]), 7_000);
    }));
    try {
      await tapEndShiftWithFakeTimers();
      await advance(5_000);
      expect(screen.getByRole("alertdialog")).toBeInTheDocument();

      await advance(5_000);
      expect(screen.getByRole("alertdialog")).toBeInTheDocument();
      expect(signOutMock).not.toHaveBeenCalled();
      expect(replaceMock).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a worker who ends the shift while the read hangs is not asked again by the wait that is still running", async () => {
    readOutboxMock.mockReset().mockImplementation(() => new Promise<WorkerOperation[]>(() => {}));
    // The real sign-out clears the session's token at once.
    signOutMock.mockImplementation(async () => {
      setAccessToken(null);
    });
    try {
      await tapEndShiftWithFakeTimers();
      await advance(2_000);
      fireEvent.click(screen.getByTestId("end-shift"));
      await advance(3_000);
      fireEvent.click(within(screen.getByRole("alertdialog")).getByTestId("end-shift-confirm"));
      await advance(0);
      expect(signOutMock).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

      // The second tap's wait runs out after the shift has ended.
      await advance(5_000);
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
      expect(signOutMock).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("on a Telugu tablet (security-10)", () => {
  it("the question, its buttons and the red line are all Telugu, with no count and no full-queue words", async () => {
    const user = userEvent.setup();
    renderTeluguShell();
    await waitFor(() => expect(document.documentElement.lang).toBe("te"));

    await user.click(await screen.findByTestId("end-shift"));

    const dialog = await screen.findByRole("alertdialog", { name: TE["worker.endShiftConfirm.title_unknown"]! });
    expect(dialog).toHaveTextContent(TE["worker.endShiftConfirm.description_unknown"]!);
    expect(dialog).not.toHaveTextContent(TE["worker.endShiftConfirm.title"]!);
    expect(dialog).not.toHaveTextContent(QUEUE_FULL_TE);
    expect(dialog.textContent ?? "").not.toMatch(ANY_DIGIT);
    // No English sentence leaks into the Telugu question.
    expect(dialog.textContent ?? "").not.toMatch(/[A-Za-z]{3,}/);
    expect(within(dialog).getByTestId("end-shift-confirm")).toHaveTextContent(TE["worker.endShiftConfirm.confirm"]!);
    expect(within(dialog).getByTestId("end-shift-cancel")).toHaveTextContent(TE["common.cancel"]!);

    const alert = screen.getByRole("alert", { hidden: true });
    expect(alert).toHaveTextContent(TE["worker.outboxUnreadable"]!);
    expect(alert).not.toHaveTextContent(QUEUE_FULL_TE);
    expect(alert.textContent ?? "").not.toMatch(/[A-Za-z]{3,}/);

    await user.click(within(dialog).getByTestId("end-shift-confirm"));
    await waitFor(() => expect(signOutMock).toHaveBeenCalledTimes(1));
    expect(replaceMock).toHaveBeenCalledWith("/worker/login");
  });
});
