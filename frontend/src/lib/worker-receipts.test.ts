/**
 * duties-10 (fe-worker-offline-8): the saved-duties panel's lists and its
 * open state. The shell adjusts the panel's state while rendering, so
 * workerReceiptsPanelFor must return its input itself once nothing changes:
 * the property test at the end holds that for any run of outbox reads.
 */

import { describe, expect, it } from "vitest";

import type { WorkerOperation } from "@/lib/worker-outbox";

import {
  ACCEPTED_RECEIPTS_SHOWN,
  allAcceptedWorkerReceiptsPanel,
  closedWorkerReceiptsPanel,
  toggledWorkerReceiptsPanel,
  workerReceiptsList,
  workerReceiptsPanelFor,
  type WorkerReceiptsPanel,
} from "./worker-receipts";

const SCOPE = "7:3";

function receipt(sequence: number, state: WorkerOperation["state"], reason?: string): WorkerOperation {
  return {
    id: `op-${sequence}`, path: `/api/tasks/${100 + sequence}/complete`, method: "POST", body: null,
    idempotencyKey: `key-${sequence}`, queuedAt: sequence * 60_000, sequence, state,
    actorScope: "7", farmScope: "3", ...(reason === undefined ? {} : { reason }),
  };
}

const ids = (records: readonly WorkerOperation[]) => records.map((record) => record.id);
const sequenceIds = (...sequences: number[]) => sequences.map((sequence) => `op-${sequence}`);

describe("workerReceiptsList", () => {
  it("lists every saved duty that waits or needs review, oldest first, and the newest 20 accepted, newest first", () => {
    const records = [
      receipt(1, "review", "conflict"),
      receipt(2, "pending"),
      ...Array.from({ length: 25 }, (_, index) => receipt(3 + index, "sent")),
      receipt(28, "review", "offline-untrusted"),
    ];
    const list = workerReceiptsList(records, false);
    expect(ids(list.needsAction)).toEqual(sequenceIds(1, 2, 28));
    expect(list.accepted).toHaveLength(ACCEPTED_RECEIPTS_SHOWN);
    expect(ids(list.accepted)).toEqual(sequenceIds(...Array.from({ length: 20 }, (_, index) => 27 - index)));
    expect(list.acceptedTotal).toBe(25);
  });

  it("lists every accepted receipt when asked, newest first", () => {
    const records = Array.from({ length: 25 }, (_, index) => receipt(1 + index, "sent"));
    const list = workerReceiptsList(records, true);
    expect(ids(list.accepted)).toEqual(sequenceIds(...Array.from({ length: 25 }, (_, index) => 25 - index)));
    expect(list.acceptedTotal).toBe(25);
    expect(list.needsAction).toEqual([]);
  });

  it("leaves the outbox's records as they were", () => {
    const records = [receipt(1, "sent"), receipt(2, "sent"), receipt(3, "pending")];
    const copy = [...records];
    workerReceiptsList(records, false);
    workerReceiptsList(records, true);
    expect(records).toEqual(copy);
  });
});

describe("workerReceiptsPanelFor", () => {
  const closed = closedWorkerReceiptsPanel(SCOPE);

  it("opens for a receipt needing review the panel has not seen, and not again for the same one", () => {
    const opened = workerReceiptsPanelFor(closed, SCOPE, [receipt(1, "review", "conflict")]);
    expect(opened).toMatchObject({ open: true, reviewIds: ["op-1"] });
    const closedByWorker = toggledWorkerReceiptsPanel(opened, SCOPE, false);
    expect(workerReceiptsPanelFor(closedByWorker, SCOPE, [receipt(1, "review", "conflict"), receipt(2, "sent")]))
      .toBe(closedByWorker);
  });

  it("opens again for one that left review and came back", () => {
    const opened = workerReceiptsPanelFor(closed, SCOPE, [receipt(1, "review", "conflict")]);
    const closedByWorker = toggledWorkerReceiptsPanel(opened, SCOPE, false);
    const retried = workerReceiptsPanelFor(closedByWorker, SCOPE, [receipt(1, "pending")]);
    expect(retried).toMatchObject({ open: false, reviewIds: [] });
    expect(workerReceiptsPanelFor(retried, SCOPE, [receipt(1, "review", "conflict")])).toMatchObject({ open: true });
  });

  it("stays closed for saved duties that only wait to send, or were accepted", () => {
    expect(workerReceiptsPanelFor(closed, SCOPE, [receipt(1, "pending"), receipt(2, "sent")])).toBe(closed);
  });

  it("never closes by itself while it has something to show", () => {
    const opened = workerReceiptsPanelFor(closed, SCOPE, [receipt(1, "review", "offline-untrusted")]);
    const resolved = workerReceiptsPanelFor(opened, SCOPE, [receipt(1, "pending")]);
    expect(resolved).toMatchObject({ open: true, reviewIds: [] });
  });

  it("starts closed for another worker or farm, and once it has nothing to show", () => {
    const opened = allAcceptedWorkerReceiptsPanel(
      workerReceiptsPanelFor(closed, SCOPE, [receipt(1, "review", "conflict"), receipt(2, "sent")]),
      SCOPE,
    );
    expect(workerReceiptsPanelFor(opened, "8:3", [receipt(3, "pending")])).toEqual(closedWorkerReceiptsPanel("8:3"));
    expect(workerReceiptsPanelFor(opened, SCOPE, [])).toEqual(closed);
    // The next worker's own review still opens it.
    expect(workerReceiptsPanelFor(opened, "8:3", [receipt(3, "review", "conflict")]))
      .toMatchObject({ scopeKey: "8:3", open: true, reviewIds: ["op-3"], showAllAccepted: false });
  });

  it("returns the panel itself, whatever the reads, once it has taken them in", () => {
    // A small deterministic generator: every run of reads must reach a fixed
    // point in one step, or the shell's adjustment while rendering would loop.
    let seed = 20261210;
    const next = () => { seed = (seed * 1103515245 + 12345) % 2 ** 31; return seed; };
    const states: WorkerOperation["state"][] = ["pending", "review", "sent"];
    let panel: WorkerReceiptsPanel = closedWorkerReceiptsPanel(SCOPE);
    for (let step = 0; step < 500; step++) {
      const scope = next() % 7 === 0 ? "8:3" : SCOPE;
      const count = next() % 6;
      const records = Array.from({ length: count }, (_, index) => {
        const state = states[next() % 3]!;
        return receipt(1 + ((index * 3 + next()) % 9), state, state === "review" ? "conflict" : undefined);
      }).filter((record, index, all) => all.findIndex((other) => other.id === record.id) === index);
      if (next() % 5 === 0) panel = toggledWorkerReceiptsPanel(panel, panel.scopeKey, next() % 2 === 0);
      if (next() % 9 === 0) panel = allAcceptedWorkerReceiptsPanel(panel, panel.scopeKey);
      const adjusted = workerReceiptsPanelFor(panel, scope, records);
      expect(workerReceiptsPanelFor(adjusted, scope, records)).toBe(adjusted);
      panel = adjusted;
    }
  });
});

describe("the worker's own taps", () => {
  it("closing the panel goes back to the newest accepted receipts; opening keeps the choice", () => {
    const open = toggledWorkerReceiptsPanel(closedWorkerReceiptsPanel(SCOPE), SCOPE, true);
    const all = allAcceptedWorkerReceiptsPanel(open, SCOPE);
    expect(all.showAllAccepted).toBe(true);
    expect(allAcceptedWorkerReceiptsPanel(all, SCOPE)).toBe(all);
    expect(toggledWorkerReceiptsPanel(all, SCOPE, false)).toMatchObject({ open: false, showAllAccepted: false });
    expect(toggledWorkerReceiptsPanel(all, SCOPE, true)).toBe(all);
  });

  it("a tap meant for another worker's panel changes nothing", () => {
    const panel = closedWorkerReceiptsPanel(SCOPE);
    expect(toggledWorkerReceiptsPanel(panel, "8:3", true)).toBe(panel);
    expect(allAcceptedWorkerReceiptsPanel(panel, "8:3")).toBe(panel);
  });
});
