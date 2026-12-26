/**
 * duties-10 (fe-worker-offline-8): the tablet's saved-duties panel lists every
 * saved duty that still waits to send or needs review, with its buttons, before
 * the accepted receipts, and caps only the accepted history: the newest 20,
 * then 'Show all accepted'. It opens by itself when a saved duty comes to need
 * review.
 *
 * Before this the panel listed the last 20 records of any kind. 'Sent'
 * receipts stay until the worker clears them, so after a normal day of online
 * work an older offline draft (Confirm, Discard) or a refused action (Retry,
 * Dismiss) dropped out of the list while the header still counted it: the
 * draft was never sent, and the duty stayed locked on the board.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { interpolate, LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import type { OutboxRun, WorkerOperation } from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";

type SessionUser = { id: number; email: string; name: string; must_change_password: boolean };

const { outbox, session, confirmDraftMock, discardDraftMock, resolveReviewMock } = vi.hoisted(() => ({
  outbox: {
    onChange: null as ((records: WorkerOperation[], run?: OutboxRun) => void) | null,
  },
  // One user object per worker, as the real AuthProvider keeps it: a fresh
  // object on every render would restart the shell's outbox.
  session: {
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false } as SessionUser,
  },
  confirmDraftMock: vi.fn(),
  discardDraftMock: vi.fn(),
  resolveReviewMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(() => Promise.resolve()),
    user: session.user,
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: () => [],
  }),
}));

// The shell's view of the outbox; the outbox's own storage is covered by the
// worker-outbox tests.
vi.mock("@/lib/worker-outbox", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  startWorkerOutbox: (
    _getScope: unknown,
    onChange: (records: WorkerOperation[], run?: OutboxRun) => void,
  ) => {
    outbox.onChange = onChange;
    return () => undefined;
  },
  confirmOfflineWorkerDraft: confirmDraftMock,
  discardOfflineWorkerDraft: discardDraftMock,
  resolveWorkerReviewReceipt: resolveReviewMock,
}));

vi.mock("@/lib/toast", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/toast")>();
  return { ...original, toast: { ...original.toast, success: vi.fn(), error: vi.fn(), info: vi.fn() } };
});

const WORKER_7: SessionUser = { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false };
const T0 = Date.UTC(2026, 11, 14, 3, 30);

beforeEach(() => {
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  session.user = WORKER_7;
  outbox.onChange = null;
  confirmDraftMock.mockReset().mockResolvedValue(true);
  discardDraftMock.mockReset().mockResolvedValue(true);
  resolveReviewMock.mockReset().mockResolvedValue(true);
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({ access_token: "worker-test-token", user: WORKER_7 })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** One saved duty: the action the tablet saved at `sequence`, on duty
 * 100 + sequence. Its id stays the same whatever state it is in, as in the
 * outbox. */
function receipt(
  sequence: number,
  state: WorkerOperation["state"],
  extra: Partial<WorkerOperation> = {},
): WorkerOperation {
  const queuedAt = T0 + sequence * 60_000;
  return {
    id: `op-${sequence}`,
    path: `/api/tasks/${100 + sequence}/complete`,
    method: "POST",
    body: null,
    idempotencyKey: `key-${sequence}`,
    queuedAt,
    sequence,
    state,
    actorScope: "7",
    farmScope: "3",
    ...(state === "sent" ? { settledAt: queuedAt + 1_000 } : {}),
    ...extra,
  };
}

/** A Done the server refused (409), kept on the tablet for review. */
const refused = (sequence: number) => receipt(sequence, "review", {
  reason: "conflict", status: 409, detail: "Task is not pending", settledAt: T0 + sequence * 60_000 + 1_000,
});
/** A Done saved on the offline page, waiting for the worker's Confirm. */
const draft = (sequence: number) => receipt(sequence, "review", { reason: "offline-untrusted" });
const waiting = (sequence: number) => receipt(sequence, "pending");
const accepted = (sequence: number) => receipt(sequence, "sent");
/** `count` duties done online and accepted, from `first` on. */
const acceptedFrom = (first: number, count: number) =>
  Array.from({ length: count }, (_, index) => accepted(first + index));

/** fe-worker-offline-8's day: yesterday's refused Done (sequence 4), an
 * offline draft (5), then 25 duties done online and accepted (6 to 30). */
function findingDay(): WorkerOperation[] {
  return [refused(4), draft(5), ...acceptedFrom(6, 25)];
}

function shell() {
  return <WorkerShell><p>duty board</p></WorkerShell>;
}

async function renderShell(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    language === "te" ? <LanguageProvider>{shell()}</LanguageProvider> : shell(),
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  await screen.findByTestId("end-shift");
  expect(outbox.onChange).toBeTypeOf("function");
  return view;
}

/** The outbox's next read of this worker's saved duties. */
async function report(records: WorkerOperation[]) {
  await act(async () => { outbox.onChange?.(records, { trigger: "poll", drain: null }); });
}

/** A Telugu catalog value this test reads; it must exist, or a matcher
 * given `undefined` would accept any text. */
function teluguOf(key: MessageKey): string {
  const value = te[key];
  expect(value, key).toBeTruthy();
  return value ?? "";
}

/** The saved-duties panel, found by its title. */
function panel(title: string = en["worker.receipts.title"]): HTMLElement {
  const details = screen.getByText(title).closest("details");
  expect(details).not.toBeNull();
  return details as HTMLElement;
}

async function tapPanelTitle(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByText(en["worker.receipts.title"]));
}

/** The saved duties a list shows, top to bottom, by record id. */
function listed(list: HTMLElement): string[] {
  return within(list).getAllByRole("listitem").map((item) => item.getAttribute("data-testid") ?? "");
}

/** Rows for these sequences, in this order. */
const rows = (...sequences: number[]) => sequences.map((sequence) => `worker-receipt-op-${sequence}`);
/** Sequences from `from` down to `to`. */
const down = (from: number, to: number) => Array.from({ length: from - to + 1 }, (_, index) => from - index);

const REVIEW_BUTTONS = [
  "worker-retry-review-op-4",
  "worker-dismiss-review-op-4",
  "worker-confirm-offline-op-5",
  "worker-discard-offline-op-5",
];

describe("the saved-duties panel lists every saved duty that needs action (duties-10)", () => {
  it("keeps yesterday's refused Done and the offline draft, with their buttons, under 25 newer accepted receipts, and opens by itself", async () => {
    await renderShell();
    await report(findingDay());

    // The header counts both, as before.
    expect(screen.getByText("2 need review")).toBeInTheDocument();
    // The panel is open without a tap, and lists both with their buttons.
    expect(panel()).toHaveAttribute("open");
    for (const id of REVIEW_BUTTONS) {
      expect(screen.getByTestId(id), id).toBeVisible();
      expect(screen.getByTestId(id), id).toBeEnabled();
    }
    expect(listed(screen.getByTestId("worker-receipts-needs-action"))).toEqual(rows(4, 5));
    // Only the accepted history is capped: its newest 20, newest first.
    expect(listed(screen.getByTestId("worker-receipts-accepted"))).toEqual(rows(...down(30, 11)));
    const showAll = screen.getByTestId("worker-receipts-show-all-accepted");
    expect(showAll).toHaveTextContent("Show all 25 accepted receipts");
    expect(showAll).toBeVisible();
  });

  it("acts on those old receipts: Confirm sends the draft's id, Retry the refused Done's", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report(findingDay());

    await user.click(screen.getByTestId("worker-confirm-offline-op-5"));
    await waitFor(() => expect(confirmDraftMock).toHaveBeenCalledWith(currentRequestScope(), "op-5"));
    await user.click(screen.getByTestId("worker-retry-review-op-4"));
    await waitFor(() => expect(resolveReviewMock).toHaveBeenCalledWith(currentRequestScope(), "op-4", "retry"));
    expect(discardDraftMock).not.toHaveBeenCalled();
  });

  it("'Show all accepted' lists every accepted receipt, and the saved duties that need action stay first", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report(findingDay());

    await user.click(screen.getByTestId("worker-receipts-show-all-accepted"));

    expect(listed(screen.getByTestId("worker-receipts-accepted"))).toEqual(rows(...down(30, 6)));
    expect(screen.queryByTestId("worker-receipts-show-all-accepted")).not.toBeInTheDocument();
    expect(listed(screen.getByTestId("worker-receipts-needs-action"))).toEqual(rows(4, 5));
  });

  it("lists a duty still waiting to send however many were accepted after it, and stays closed when nothing needs review", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([waiting(1), ...acceptedFrom(2, 25)]);

    // A saved duty that sends by itself asks nothing of the worker: the
    // panel stays closed until tapped, as before.
    expect(panel()).not.toHaveAttribute("open");
    await tapPanelTitle(user);
    expect(panel()).toHaveAttribute("open");

    const needsAction = screen.getByTestId("worker-receipts-needs-action");
    expect(needsAction).toBeVisible();
    expect(listed(needsAction)).toEqual(rows(1));
    expect(within(needsAction).getByRole("listitem")).toHaveTextContent(en["worker.receipts.pending"]);
    expect(listed(screen.getByTestId("worker-receipts-accepted"))).toEqual(rows(...down(26, 7)));
  });

  it("lists what waits or needs review first, oldest first, then the accepted receipts, newest first", async () => {
    await renderShell();
    await report([refused(1), accepted(2), waiting(3), accepted(4), draft(5)]);

    const needsAction = screen.getByTestId("worker-receipts-needs-action");
    const acceptedList = screen.getByTestId("worker-receipts-accepted");
    expect(listed(needsAction)).toEqual(rows(1, 3, 5));
    expect(listed(acceptedList)).toEqual(rows(4, 2));
    expect(needsAction.compareDocumentPosition(acceptedList) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(needsAction).toHaveAccessibleName(en["worker.receipts.needsAction"]);
    expect(acceptedList).toHaveAccessibleName(en["worker.receipts.acceptedList"]);
    // Both lists sit inside the one receipts list the other tests read.
    expect(within(screen.getByTestId("worker-receipts")).getAllByRole("listitem")).toHaveLength(5);
    // At 20 accepted receipts or fewer there is no more to show.
    expect(screen.queryByTestId("worker-receipts-show-all-accepted")).not.toBeInTheDocument();
  });

  it("caps nothing at 20 accepted receipts", async () => {
    await renderShell();
    await report([draft(1), ...acceptedFrom(2, 20)]);

    expect(listed(screen.getByTestId("worker-receipts-accepted"))).toEqual(rows(...down(21, 2)));
    expect(screen.queryByTestId("worker-receipts-show-all-accepted")).not.toBeInTheDocument();
  });

  it("with no accepted receipts lists only what needs action", async () => {
    await renderShell();
    await report([waiting(1), draft(2)]);

    expect(listed(screen.getByTestId("worker-receipts-needs-action"))).toEqual(rows(1, 2));
    expect(screen.queryByTestId("worker-receipts-accepted")).not.toBeInTheDocument();
  });
});

describe("the panel opens by itself when a saved duty comes to need review (duties-10)", () => {
  it("opens when the server refuses a saved Done; the worker may close it; the same receipts leave it closed; a new one opens it again", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([waiting(1), accepted(2)]);
    expect(panel()).not.toHaveAttribute("open");

    // The drain sends the Done and the server refuses it.
    await report([refused(1), accepted(2)]);
    expect(panel()).toHaveAttribute("open");
    expect(screen.getByTestId("worker-retry-review-op-1")).toBeVisible();

    // The worker closes it to see the board. Later reads of the same
    // receipts, and more accepted ones, leave it closed.
    await tapPanelTitle(user);
    expect(panel()).not.toHaveAttribute("open");
    await report([refused(1), accepted(2)]);
    await report([refused(1), accepted(2), accepted(3)]);
    expect(panel()).not.toHaveAttribute("open");

    // An offline draft now waits for the worker's Confirm: it opens again.
    await report([refused(1), accepted(2), accepted(3), draft(4)]);
    expect(panel()).toHaveAttribute("open");
    expect(screen.getByTestId("worker-confirm-offline-op-4")).toBeVisible();
  });

  it("opens again for a receipt that was retried and refused again", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([refused(1)]);
    await tapPanelTitle(user);
    expect(panel()).not.toHaveAttribute("open");

    // Retried from the duty card (the weighing round's Done), it waits to
    // send again; the server refuses it again.
    await report([waiting(1)]);
    expect(panel()).not.toHaveAttribute("open");
    await report([refused(1)]);
    expect(panel()).toHaveAttribute("open");
  });

  it("stays open while the worker deals with the receipts, until the worker closes it", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([draft(1), accepted(2)]);
    expect(panel()).toHaveAttribute("open");

    // Confirmed: nothing needs review any more, and the panel stays open.
    await user.click(screen.getByTestId("worker-confirm-offline-op-1"));
    await waitFor(() => expect(confirmDraftMock).toHaveBeenCalledWith(currentRequestScope(), "op-1"));
    await report([waiting(1), accepted(2)]);
    await report([accepted(1), accepted(2)]);
    expect(panel()).toHaveAttribute("open");

    await tapPanelTitle(user);
    expect(panel()).not.toHaveAttribute("open");
  });

  it("starts closed again once it has had nothing to show", async () => {
    await renderShell();
    await report([draft(1)]);
    expect(panel()).toHaveAttribute("open");

    // The draft is discarded: the panel goes away. The next duty done online
    // brings it back closed, as it always came.
    await report([]);
    expect(screen.queryByText(en["worker.receipts.title"])).not.toBeInTheDocument();
    await report([accepted(2)]);
    expect(panel()).not.toHaveAttribute("open");
  });

  it("starts closed for the next worker on this tablet when nothing of theirs needs review", async () => {
    const view = await renderShell();
    await report([refused(1)]);
    expect(panel()).toHaveAttribute("open");

    // Handover: the next worker signs in on the same tablet.
    setAccessToken("next-worker-token", 8);
    session.user = { id: 8, email: "next@farm.in", name: "Next Worker", must_change_password: false };
    view.rerender(shell());
    await waitFor(() => expect(screen.getByTestId("worker-identity")).toHaveTextContent("Next Worker"));
    await report([
      receipt(2, "pending", { actorScope: "8" }),
      receipt(3, "sent", { actorScope: "8" }),
    ]);

    expect(panel()).not.toHaveAttribute("open");
    expect(listed(screen.getByTestId("worker-receipts-needs-action"))).toEqual(rows(2));
  });

  it("closing the panel goes back to the newest 20 accepted receipts", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report(findingDay());
    await user.click(screen.getByTestId("worker-receipts-show-all-accepted"));
    expect(listed(screen.getByTestId("worker-receipts-accepted"))).toHaveLength(25);

    await tapPanelTitle(user);
    expect(panel()).not.toHaveAttribute("open");
    await tapPanelTitle(user);
    expect(panel()).toHaveAttribute("open");

    expect(listed(screen.getByTestId("worker-receipts-accepted"))).toEqual(rows(...down(30, 11)));
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toBeVisible();
  });
});

describe("the panel in Telugu (duties-10)", () => {
  it("names the list of saved duties that need action, and the button that shows every accepted receipt", async () => {
    await renderShell("te");
    await report(findingDay());

    await waitFor(() => expect(panel(teluguOf("worker.receipts.title"))).toHaveAttribute("open"));
    expect(screen.getByTestId("worker-receipts-needs-action")).toHaveAccessibleName(
      teluguOf("worker.receipts.needsAction"),
    );
    expect(screen.getByTestId("worker-receipts-accepted")).toHaveAccessibleName(
      teluguOf("worker.receipts.acceptedList"),
    );
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toHaveTextContent(
      interpolate(teluguOf("worker.receipts.showAllAccepted"), { count: 25 }),
    );
  });
});
