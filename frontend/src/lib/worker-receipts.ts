/**
 * duties-10 (fe-worker-offline-8): what the tablet's saved-duties panel lists,
 * and when it opens by itself.
 *
 * The panel used to list the last 20 records of any kind. Accepted ('sent')
 * receipts stay on the tablet until the worker clears them, so after a normal
 * day of online work an older offline draft (Confirm, Discard) or a refused
 * action (Retry, Dismiss) dropped out of the list while the header still
 * counted it: the draft was never sent, and the duty stayed locked on the
 * board. Now every saved duty still waiting to send or needing review is
 * listed, with its buttons, before the accepted receipts, and only the
 * accepted history is capped. That list is bounded by the outbox itself:
 * at most 100 unsent records per worker and farm (worker-outbox.ts
 * MAX_PENDING).
 */

import {
  isReceiptDueDate,
  MAX_RECEIPT_ANIMAL_TAG,
  MAX_RECEIPT_TITLE,
  receiptLabelText,
  type WorkerOperation,
} from "@/lib/worker-outbox";

/** How many accepted receipts the panel lists until the worker asks for all. */
export const ACCEPTED_RECEIPTS_SHOWN = 20;

/**
 * duties-11 (fe-worker-offline-9): what one saved action is, for its row in
 * the panel and the Dismiss question.
 *
 * Each row used to say only 'Duty 4821' and its state, so a worker confirming
 * an offline draft could not tell which duty it was, whether it was a Done or
 * a Skip, or that it was recorded on the offline page, maybe by someone else
 * holding the tablet.
 */
export type WorkerReceiptLabel = {
  /** Done or Skip, read from the saved request itself: the action the server
   * will receive, whatever the label says. Null for a request the tablet
   * cannot replay (an unsupported one imported from an old queue). */
  kind: "complete" | "skip" | null;
  /** The duty's number from the request, else the record's id: the
   * 'Duty {id}' fallback for a record without a usable label. */
  taskId: string;
  /** The duty's title as the tablet showed it when the action was saved;
   * null for a record an older build saved, or a label that is unusable. */
  title: string | null;
  /** YYYY-MM-DD, only with a title. */
  dueDate: string | null;
  /** The animal's ear tag, only with a title. */
  animalTag: string | null;
  /** Recorded on the offline page without sign-in: marked by its origin, or,
   * for a record an older build saved, by its offline-draft reason while it
   * waits and by the confirmation only such a draft gets once confirmed. */
  offlineDraft: boolean;
};

const TASK_ACTION = /^\/api\/tasks\/(\d+)\/(complete|skip)$/;
const TASK_NUMBER = /\/tasks\/(\d+)/;

/** Whether a duty's title already names this ear tag as a tag of its own
 * ('K-17' in 'Wean kid K-17' or in 'K-17కి'), so the receipt need not name
 * the animal again; 'K-1' inside 'K-17' does not count. */
export function titleNamesTag(title: string, tag: string): boolean {
  const escaped = tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|[^A-Za-z0-9])${escaped}(?:$|[^A-Za-z0-9])`).test(title);
}

/** What one saved action is. The label is checked again here, on every read:
 * the device store holds whatever an older or newer build wrote. */
export function workerReceiptLabel(record: WorkerOperation): WorkerReceiptLabel {
  const action = TASK_ACTION.exec(record.path);
  const stored: unknown = record.display;
  const display = stored !== null && typeof stored === "object" && !Array.isArray(stored)
    ? stored as Record<string, unknown> : null;
  const title = display !== null ? receiptLabelText(display.title, MAX_RECEIPT_TITLE) : null;
  // A due date or tag only with a usable title.
  const labelled = title !== null ? display : null;
  const dueDate = labelled !== null && isReceiptDueDate(labelled.dueDate) ? labelled.dueDate : null;
  const animalTag = labelled !== null ? receiptLabelText(labelled.animalTag, MAX_RECEIPT_ANIMAL_TAG) : null;
  return {
    kind: action !== null ? action[2] as "complete" | "skip" : null,
    taskId: action?.[1] ?? TASK_NUMBER.exec(record.path)?.[1] ?? record.id,
    title,
    dueDate,
    animalTag,
    offlineDraft: record.origin === "offline-draft" || record.reason === "offline-untrusted" ||
      typeof record.confirmedAt === "number",
  };
}

export type WorkerReceiptsList = {
  /** Every saved duty still waiting to send or needing review, oldest first:
   * the order they were saved, and the order the outbox sends them. */
  needsAction: readonly WorkerOperation[];
  /** The accepted receipts to list, newest first. */
  accepted: readonly WorkerOperation[];
  /** How many accepted receipts the tablet holds for this worker and farm. */
  acceptedTotal: number;
};

/** The panel's lists, from the outbox's records (in sequence order). */
export function workerReceiptsList(
  records: readonly WorkerOperation[],
  showAllAccepted: boolean,
): WorkerReceiptsList {
  const needsAction = records.filter((record) => record.state !== "sent");
  const accepted = records.filter((record) => record.state === "sent");
  const shown = showAllAccepted ? accepted : accepted.slice(-ACCEPTED_RECEIPTS_SHOWN);
  return { needsAction, accepted: [...shown].reverse(), acceptedTotal: accepted.length };
}

/** The panel's own state, for one worker on one farm. */
export type WorkerReceiptsPanel = {
  /** The worker and farm it belongs to (the shell's `${user}:${farm}`). */
  scopeKey: string;
  open: boolean;
  /** The receipts needing review the panel has already opened for. */
  reviewIds: readonly string[];
  /** The worker asked for every accepted receipt. */
  showAllAccepted: boolean;
};

export function closedWorkerReceiptsPanel(scopeKey: string): WorkerReceiptsPanel {
  return { scopeKey, open: false, reviewIds: [], showAllAccepted: false };
}

function samePanel(a: WorkerReceiptsPanel, b: WorkerReceiptsPanel): boolean {
  return a.scopeKey === b.scopeKey && a.open === b.open && a.showAllAccepted === b.showAllAccepted &&
    a.reviewIds.length === b.reviewIds.length && a.reviewIds.every((id, index) => id === b.reviewIds[index]);
}

/**
 * The panel for this worker's records now.
 *
 * - It opens by itself when a saved duty comes to need review: a refusal to
 *   retry or dismiss, an offline draft to confirm or discard, a save left too
 *   long. One the panel has already opened for does not open it again, so
 *   the worker may close it to see the board; one that comes back to review
 *   after a retry does.
 * - It never closes by itself while it has something to show: dealing with
 *   the last review leaves it open on what happened.
 * - It starts closed for each worker and farm, and again once it has had
 *   nothing to show (the panel is not drawn then), as it always started.
 *
 * Returns `previous` itself when nothing changes, so the shell can adjust
 * its state while rendering and stop at once.
 */
export function workerReceiptsPanelFor(
  previous: WorkerReceiptsPanel,
  scopeKey: string,
  records: readonly WorkerOperation[],
): WorkerReceiptsPanel {
  const base = previous.scopeKey === scopeKey && records.length > 0
    ? previous : closedWorkerReceiptsPanel(scopeKey);
  const reviewIds = records.filter((record) => record.state === "review").map((record) => record.id);
  const arrived = reviewIds.some((id) => !base.reviewIds.includes(id));
  const next = arrived || reviewIds.length !== base.reviewIds.length
    ? { ...base, open: base.open || arrived, reviewIds }
    : base;
  return samePanel(next, previous) ? previous : next;
}

/** The worker opened or closed the panel. Closing it goes back to the newest
 * accepted receipts. A panel of another worker or farm is left alone. */
export function toggledWorkerReceiptsPanel(
  previous: WorkerReceiptsPanel,
  scopeKey: string,
  open: boolean,
): WorkerReceiptsPanel {
  if (previous.scopeKey !== scopeKey || previous.open === open) return previous;
  return { ...previous, open, showAllAccepted: open && previous.showAllAccepted };
}

/** The worker asked for every accepted receipt. */
export function allAcceptedWorkerReceiptsPanel(
  previous: WorkerReceiptsPanel,
  scopeKey: string,
): WorkerReceiptsPanel {
  if (previous.scopeKey !== scopeKey || previous.showAllAccepted) return previous;
  return { ...previous, showAllAccepted: true };
}
