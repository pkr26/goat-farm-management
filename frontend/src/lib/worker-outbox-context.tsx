"use client";

/**
 * duties-09 (UI-053, fe-worker-offline-7): the worker shell's saved duties,
 * handed to the duty board so each card shows what this tablet holds for it.
 *
 * The board's list comes from the server and the outbox lives on the tablet;
 * before this, a card knew nothing of its saved duty. After the signal
 * returned, a duty finished offline came back with its Done button while its
 * saved Done was still waiting to send (or had just been sent), and a re-tap
 * saved a second action with a new key that the server refused.
 *
 * The shell (worker/layout.tsx) provides this worker's records on this farm;
 * outside the shell there are none, and every card shows the board alone.
 */

import { createContext, useContext } from "react";

import type { WorkerOperation } from "@/lib/worker-outbox";

export type WorkerOutboxView = { records: readonly WorkerOperation[] };

export const WorkerOutboxContext = createContext<WorkerOutboxView | null>(null);

const NO_RECORDS: readonly WorkerOperation[] = [];

/** This worker's saved duties on this farm, as the shell last read them. */
export function useWorkerOutboxRecords(): readonly WorkerOperation[] {
  return useContext(WorkerOutboxContext)?.records ?? NO_RECORDS;
}

/** What the tablet holds for one duty card:
 * - pending: a Done or Skip saved on the tablet and waiting to send;
 * - review: a saved action that needs the worker or the manager (a refusal,
 *   an offline draft to confirm, a save left too long). `retryable` marks the
 *   one refusal whose own sentence tells the worker to tap Done again
 *   (duties-fu-03: the weighing round refused until its weights are
 *   entered), so that card keeps its Done;
 * - sent: delivered after the board's list was read, so the list may not
 *   show it yet: the card is shown as done until the board's reload. */
export type DutyOutboxState =
  | { kind: "pending" }
  | { kind: "review"; retryable: boolean }
  | { kind: "sent" };

const TASK_ACTION_PATH = /^\/api\/tasks\/(\d+)\/(?:complete|skip)$/;

/** A review the worker must resolve outranks a save waiting to send, which
 * outranks the one refusal the card's own Done retries, which outranks a
 * delivery the board has not caught up with. */
function rank(state: DutyOutboxState): number {
  switch (state.kind) {
    case "review":
      return state.retryable ? 2 : 4;
    case "pending":
      return 3;
    case "sent":
      return 1;
  }
}

/**
 * Each duty's state, by task id, from the shell's records.
 *
 * `boardReadStartedAt` is when the server read behind the board's list
 * started: a duty sent after that moment may still be listed as pending, so
 * it shows as sent; one sent before it is history, and the board's answer
 * stands (a duty the verifier sent back after it was done is pending again).
 */
export function dutyOutboxStates(
  records: readonly WorkerOperation[],
  boardReadStartedAt: number,
  retryableReview: (record: WorkerOperation) => boolean,
): ReadonlyMap<number, DutyOutboxState> {
  const states = new Map<number, DutyOutboxState>();
  for (const record of records) {
    const match = TASK_ACTION_PATH.exec(record.path);
    if (match === null) continue;
    const taskId = Number(match[1]);
    let state: DutyOutboxState;
    if (record.state === "review") state = { kind: "review", retryable: retryableReview(record) };
    else if (record.state === "pending") state = { kind: "pending" };
    else if (typeof record.settledAt === "number" && record.settledAt > boardReadStartedAt) state = { kind: "sent" };
    else continue;
    const current = states.get(taskId);
    if (current === undefined || rank(state) > rank(current)) states.set(taskId, state);
  }
  return states;
}
