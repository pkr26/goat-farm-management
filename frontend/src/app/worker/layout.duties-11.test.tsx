/**
 * duties-11 (fe-worker-offline-9): the tablet's saved-duties panel says what
 * each saved action is, so the worker can check an offline draft before
 * confirming it.
 *
 * Before this every row said only 'Duty 4821' and its state: no duty name, no
 * due date, not whether it was a Done or a Skip, and nothing to say it was
 * recorded on the offline page, perhaps by someone else holding the tablet. A
 * worker confirming such a draft confirmed blind, and a skipped health duty
 * could be recorded as their decision. Now each row reads 'Completed: <title>'
 * or 'Skipped: <title>' with a tick or a cross, the due date and when it was
 * recorded, and 'Recorded without sign-in' for an action saved on the offline
 * page (kept after the worker confirms it). The Dismiss question names the
 * duty the same way. A record an older build saved falls back to 'Duty {id}'.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { formatDate, formatFarmDateTime } from "@/lib/format";
import { interpolate, LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import type { OutboxRun, WorkerOperation } from "@/lib/worker-outbox";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";

type SessionUser = { id: number; email: string; name: string; must_change_password: boolean };

const { outbox, confirmDraftMock, discardDraftMock, resolveReviewMock } = vi.hoisted(() => ({
  outbox: {
    onChange: null as ((records: WorkerOperation[], run?: OutboxRun) => void) | null,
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

const WORKER_7: SessionUser = { id: 7, email: "pin@farm.in", name: "Lakshmi", must_change_password: false };

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(() => Promise.resolve()),
    user: WORKER_7,
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: () => [],
  }),
}));

// The shell's view of the outbox; storage is covered by the outbox's tests.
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

/** 14 December 2026, 9:00 am on the farm (Asia/Kolkata). */
const T0 = Date.UTC(2026, 11, 14, 3, 30);
const DUE = "2026-12-01";
const TROUGHS = "Scrub the water troughs";
const WEAN = "Wean kid K-17 into the kid pen";

beforeEach(() => {
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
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

/** One saved action on duty `task`, saved at T0 + `sequence` minutes. */
function saved(
  sequence: number,
  task: number,
  extra: Partial<WorkerOperation> = {},
): WorkerOperation {
  const queuedAt = T0 + (sequence - 1) * 60_000;
  return {
    id: `op-${sequence}`, path: `/api/tasks/${task}/complete`, method: "POST", body: null,
    idempotencyKey: `key-${sequence}`, queuedAt, sequence, state: "pending", actorScope: "7", farmScope: "3",
    ...extra,
  };
}

const label = (title: string, more: Partial<NonNullable<WorkerOperation["display"]>> = {}) =>
  ({ display: { title, dueDate: DUE, ...more } });
const SKIP = { path: "/api/tasks/12/skip", body: '{"reason":"Skipped on the tablet"}' };
/** A Skip recorded on the offline page, waiting for the worker's Confirm. */
const offlineSkip = (sequence: number) => saved(sequence, 12, {
  ...SKIP, state: "review", reason: "offline-untrusted", origin: "offline-draft", ...label(WEAN),
});

async function renderShell(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const shell = <WorkerShell><p>duty board</p></WorkerShell>;
  const view = renderWithProviders(
    language === "te" ? <LanguageProvider>{shell}</LanguageProvider> : shell,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  await screen.findByTestId("end-shift");
  expect(outbox.onChange).toBeTypeOf("function");
  return view;
}

async function report(records: WorkerOperation[]) {
  await act(async () => { outbox.onChange?.(records, { trigger: "poll", drain: null }); });
}

function teluguOf(key: MessageKey): string {
  const value = te[key];
  expect(value, key).toBeTruthy();
  return value ?? "";
}

const row = (id: string) => screen.getByTestId(`worker-receipt-${id}`);
const recorded = (sequence: number) =>
  interpolate(en["worker.receipts.recordedAt"], {
    time: formatFarmDateTime(new Date(T0 + (sequence - 1) * 60_000).toISOString()),
  });

async function openPanel(user: ReturnType<typeof userEvent.setup>) {
  const details = screen.getByTestId("worker-receipts-panel");
  if (!details.hasAttribute("open")) await user.click(screen.getByText(en["worker.receipts.title"]));
  await waitFor(() => expect(details).toHaveAttribute("open"));
}

describe("duties-11: each saved action says what it is", () => {
  it("a Done from the board reads 'Completed: <title>', with a tick, its due date and when it was recorded", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([saved(1, 11, { origin: "board", ...label(TROUGHS) })]);
    await openPanel(user);

    const line = screen.getByTestId("worker-receipt-line-op-1");
    expect(line).toHaveTextContent(`Completed: ${TROUGHS}`);
    expect(line.querySelector("svg")).not.toBeNull();
    expect(row("op-1")).toHaveAttribute("data-kind", "complete");
    const meta = screen.getByTestId("worker-receipt-meta-op-1");
    expect(meta).toHaveTextContent(`Due ${formatDate(DUE, "en")}`);
    expect(meta).toHaveTextContent("Due 1 Dec 2026");
    expect(meta).toHaveTextContent(recorded(1));
    expect(meta).toHaveTextContent("Recorded 14 Dec 2026, 9:00 am");
    expect(row("op-1")).toHaveTextContent(en["worker.receipts.pending"]);
    // Saved on the board by the signed-in worker: no offline mark.
    expect(screen.queryByTestId("worker-receipt-offline-op-1")).not.toBeInTheDocument();
    expect(row("op-1")).not.toHaveTextContent(en["worker.receipts.recordedOffline"]);
    expect(row("op-1")).not.toHaveTextContent("Duty 11");
  });

  it("a Skip reads 'Skipped: <title>' with a cross, never 'Completed'", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([saved(1, 12, { ...SKIP, origin: "board", ...label(WEAN), state: "sent", settledAt: T0 + 1_000 })]);
    await openPanel(user);

    expect(screen.getByTestId("worker-receipt-line-op-1")).toHaveTextContent(`Skipped: ${WEAN}`);
    expect(row("op-1")).toHaveAttribute("data-kind", "skip");
    expect(row("op-1")).not.toHaveTextContent("Completed");
    expect(row("op-1")).toHaveTextContent(en["worker.receipts.sent"]);
  });

  it("an offline draft says it was recorded without sign-in, names the duty and the Skip, and asks the worker to confirm only their own", async () => {
    await renderShell();
    await report([offlineSkip(1)]);

    // The panel opens by itself for the draft (duties-10).
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));
    const draft = row("op-1");
    expect(within(draft).getByTestId("worker-receipt-line-op-1")).toHaveTextContent(`Skipped: ${WEAN}`);
    expect(within(draft).getByTestId("worker-receipt-meta-op-1")).toHaveTextContent("Due 1 Dec 2026");
    expect(within(draft).getByTestId("worker-receipt-offline-op-1")).toHaveTextContent(
      en["worker.receipts.recordedOffline"],
    );
    expect(draft).toHaveTextContent(en["worker.receipts.offlineHelp"]);
    expect(within(draft).getByTestId("worker-confirm-offline-op-1")).toBeVisible();
    expect(within(draft).getByTestId("worker-discard-offline-op-1")).toBeVisible();
  });

  it("keeps 'Recorded without sign-in' once the worker confirms the draft, and after it is sent", async () => {
    const user = userEvent.setup();
    await renderShell();
    const draft = offlineSkip(1);
    await report([draft]);
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));

    await user.click(screen.getByTestId("worker-confirm-offline-op-1"));
    await waitFor(() => expect(confirmDraftMock).toHaveBeenCalledWith(currentRequestScope(), "op-1"));
    await waitFor(() => expect(row("op-1")).toHaveTextContent(en["worker.receipts.pending"]));
    expect(screen.getByTestId("worker-receipt-offline-op-1")).toBeVisible();
    expect(screen.getByTestId("worker-receipt-line-op-1")).toHaveTextContent(`Skipped: ${WEAN}`);
    // The confirmation question is answered: no more help line or buttons.
    expect(row("op-1")).not.toHaveTextContent(en["worker.receipts.offlineHelp"]);
    expect(screen.queryByTestId("worker-confirm-offline-op-1")).not.toBeInTheDocument();

    await report([{ ...draft, state: "sent", reason: undefined, confirmedAt: T0 + 5_000, settledAt: T0 + 6_000 }]);
    expect(screen.getByTestId("worker-receipt-offline-op-1")).toBeVisible();
    expect(row("op-1")).toHaveTextContent(en["worker.receipts.sent"]);
  });

  it("names the animal when the title does not", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([
      saved(1, 11, { origin: "board", ...label("Check the limp", { animalTag: "G-12" }) }),
      saved(2, 12, { origin: "board", ...label(WEAN, { animalTag: "K-17" }) }),
      saved(3, 13, { origin: "board", ...label(WEAN, { animalTag: "K-1" }) }),
    ]);
    await openPanel(user);

    expect(screen.getByTestId("worker-receipt-meta-op-1")).toHaveTextContent(
      interpolate(en["worker.receipts.animal"], { tag: "G-12" }),
    );
    // The title already names K-17.
    expect(screen.getByTestId("worker-receipt-meta-op-2")).not.toHaveTextContent(
      interpolate(en["worker.receipts.animal"], { tag: "K-17" }),
    );
    // K-1 is another goat, whatever 'K-17' in the title holds.
    expect(screen.getByTestId("worker-receipt-meta-op-3")).toHaveTextContent(
      interpolate(en["worker.receipts.animal"], { tag: "K-1" }),
    );
  });

  it("falls back to 'Duty {id}' for an action an older build saved, with Done or Skip from its request", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([
      saved(1, 4821),
      saved(2, 4822, { path: "/api/tasks/4822/skip", body: '{"reason":"x"}' }),
      // An older build's offline draft: no origin, but its reason says so.
      saved(3, 4823, { state: "review", reason: "offline-untrusted" }),
    ]);
    await openPanel(user);

    expect(screen.getByTestId("worker-receipt-line-op-1")).toHaveTextContent("Completed: Duty 4821");
    expect(screen.getByTestId("worker-receipt-line-op-2")).toHaveTextContent("Skipped: Duty 4822");
    expect(screen.getByTestId("worker-receipt-line-op-3")).toHaveTextContent("Completed: Duty 4823");
    expect(screen.getByTestId("worker-receipt-offline-op-3")).toBeVisible();
    expect(screen.queryByTestId("worker-receipt-offline-op-1")).not.toBeInTheDocument();
    // No label: no due date, but the time it was recorded.
    expect(screen.getByTestId("worker-receipt-meta-op-1")).toHaveTextContent(recorded(1));
    expect(screen.getByTestId("worker-receipt-meta-op-1")).not.toHaveTextContent("Due");
  });
});

describe("duties-11: the Dismiss question names the duty", () => {
  it("shows the refused action as the panel does, and says the receipt will be removed", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([saved(1, 12, {
      ...label(WEAN), origin: "board", state: "review", reason: "conflict", status: 409,
      detail: "Weaning is blocked by an active movement hold on this kid", settledAt: T0 + 1_000,
    })]);
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));

    await user.click(screen.getByTestId("worker-dismiss-review-op-1"));
    const dialog = screen.getByRole("alertdialog", { name: en["worker.receipts.dismissTitle"] });
    const duty = within(dialog).getByTestId("worker-dismiss-review-duty");
    expect(duty).toHaveTextContent(`Completed: ${WEAN}`);
    expect(duty).toHaveTextContent("Due 1 Dec 2026");
    expect(duty).toHaveTextContent(recorded(1));
    // A screen reader hears the duty with the question, not a task number.
    expect(dialog).toHaveAccessibleDescription(expect.stringContaining(`Completed: ${WEAN}`));
    expect(dialog).toHaveAccessibleDescription(expect.stringContaining(en["worker.receipts.dismissDescription"]));
    expect(dialog).not.toHaveTextContent("Duty 12");

    await user.click(within(dialog).getByTestId("worker-dismiss-review-confirm"));
    await waitFor(() => expect(resolveReviewMock).toHaveBeenCalledWith(currentRequestScope(), "op-1", "dismiss"));
  });

  it("names an older build's receipt by its task number", async () => {
    const user = userEvent.setup();
    await renderShell();
    await report([saved(1, 4821, { state: "review", reason: "rejected", status: 422, settledAt: T0 + 1_000 })]);
    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));

    await user.click(screen.getByTestId("worker-dismiss-review-op-1"));
    const dialog = screen.getByRole("alertdialog", { name: en["worker.receipts.dismissTitle"] });
    expect(within(dialog).getByTestId("worker-dismiss-review-duty")).toHaveTextContent("Completed: Duty 4821");
  });
});

describe("duties-11: the receipts in Telugu", () => {
  it("says Done or Skip with the Telugu words, the due date and the offline mark", async () => {
    await renderShell("te");
    await report([offlineSkip(1), saved(2, 11, { origin: "board", ...label(TROUGHS) })]);

    await waitFor(() => expect(screen.getByTestId("worker-receipts-panel")).toHaveAttribute("open"));
    expect(screen.getByTestId("worker-receipt-line-op-1")).toHaveTextContent(
      interpolate(teluguOf("worker.receipts.skippedLine"), { title: WEAN }),
    );
    expect(screen.getByTestId("worker-receipt-line-op-2")).toHaveTextContent(
      interpolate(teluguOf("worker.receipts.completedLine"), { title: TROUGHS }),
    );
    expect(screen.getByTestId("worker-receipt-meta-op-1")).toHaveTextContent(
      interpolate(teluguOf("worker.receipts.due"), { date: formatDate(DUE, "te") }),
    );
    expect(screen.getByTestId("worker-receipt-offline-op-1")).toHaveTextContent(
      teluguOf("worker.receipts.recordedOffline"),
    );
    expect(row("op-1")).toHaveTextContent(teluguOf("worker.receipts.offlineHelp"));
    // The Done line uses the Done button's own word.
    expect(teluguOf("worker.receipts.completedLine")).toContain(teluguOf("worker.complete"));
  });
});
