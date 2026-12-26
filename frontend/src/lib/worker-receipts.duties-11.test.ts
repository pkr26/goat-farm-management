/**
 * duties-11 (fe-worker-offline-9): what a saved duty's receipt says it is.
 *
 * Done or Skip is read from the saved request itself (the action the server
 * will receive), never from the label, so a receipt cannot call a saved Skip
 * 'Completed'. The title, due date and tag come from the device-only label,
 * checked again on every read; a record an older build saved has none and
 * falls back to 'Duty {id}'. 'Recorded without sign-in' marks every action
 * saved on the offline page, before and after the worker confirmed it.
 */

import { describe, expect, it } from "vitest";

import type { WorkerOperation } from "@/lib/worker-outbox";

import { titleNamesTag, workerReceiptLabel } from "./worker-receipts";

function record(extra: Partial<WorkerOperation> & Record<string, unknown> = {}): WorkerOperation {
  return {
    id: "op-1", path: "/api/tasks/4821/complete", method: "POST", body: null, idempotencyKey: "key-1",
    queuedAt: Date.UTC(2026, 11, 14, 3, 30), sequence: 1, state: "pending", actorScope: "7", farmScope: "3",
    ...extra,
  } as WorkerOperation;
}

describe("duties-11: workerReceiptLabel", () => {
  it("names a board Done by its saved title, due date and tag", () => {
    expect(workerReceiptLabel(record({
      origin: "board", display: { title: "Wean kid K-17", dueDate: "2026-12-01", animalTag: "K-17" },
    }))).toEqual({
      kind: "complete", taskId: "4821", title: "Wean kid K-17", dueDate: "2026-12-01", animalTag: "K-17",
      offlineDraft: false,
    });
  });

  it("reads Skip from the saved request, whatever the label says", () => {
    const skip = record({
      path: "/api/tasks/4821/skip", body: '{"reason":"x"}',
      display: { title: "Deworm pen A", dueDate: "2026-12-01", kind: "complete" } as WorkerOperation["display"],
    });
    expect(workerReceiptLabel(skip)).toMatchObject({ kind: "skip", title: "Deworm pen A" });
  });

  it("marks an offline draft as recorded without sign-in, before and after it is confirmed and sent", () => {
    const draft = record({ state: "review", reason: "offline-untrusted", origin: "offline-draft",
      display: { title: "Deworm pen A", dueDate: "2026-12-01" } });
    expect(workerReceiptLabel(draft).offlineDraft).toBe(true);
    const confirmed = { ...draft, state: "pending" as const, reason: undefined, confirmedAt: Date.now() };
    expect(workerReceiptLabel(confirmed).offlineDraft).toBe(true);
    expect(workerReceiptLabel({ ...confirmed, state: "sent", settledAt: Date.now() }).offlineDraft).toBe(true);
  });

  it("marks an older build's offline draft too: unconfirmed by its reason, confirmed by its confirmation time", () => {
    expect(workerReceiptLabel(record({ state: "review", reason: "offline-untrusted" })).offlineDraft).toBe(true);
    expect(workerReceiptLabel(record({ state: "sent", confirmedAt: Date.now() })).offlineDraft).toBe(true);
  });

  it("does not mark a board action, a refusal or an imported legacy record", () => {
    expect(workerReceiptLabel(record({ origin: "board" })).offlineDraft).toBe(false);
    expect(workerReceiptLabel(record({ state: "review", reason: "conflict", status: 409 })).offlineDraft).toBe(false);
    expect(workerReceiptLabel(record({ legacyImported: true })).offlineDraft).toBe(false);
  });

  it("falls back to the task number for a record with no label, or a label it cannot use", () => {
    const fallback = { title: null, dueDate: null, animalTag: null };
    expect(workerReceiptLabel(record())).toMatchObject({ kind: "complete", taskId: "4821", ...fallback });
    for (const display of [
      { title: "   ", dueDate: "2026-12-01" },
      { title: 42, dueDate: "2026-12-01" },
      "Deworm pen A",
      null,
      [],
    ]) {
      expect(workerReceiptLabel(record({ display: display as unknown as WorkerOperation["display"] })), JSON.stringify(display))
        .toMatchObject({ kind: "complete", taskId: "4821", ...fallback });
    }
  });

  it("leaves out a malformed due date or tag but keeps the title", () => {
    expect(workerReceiptLabel(record({
      display: { title: "Deworm pen A", dueDate: "1 Dec", animalTag: 7 } as unknown as WorkerOperation["display"],
    }))).toMatchObject({ title: "Deworm pen A", dueDate: null, animalTag: null });
  });

  it("knows when a title already names the animal: as a tag of its own, never inside a longer tag", () => {
    expect(titleNamesTag("Wean kid K-17 into the kid pen", "K-17")).toBe(true);
    expect(titleNamesTag("K-17", "K-17")).toBe(true);
    expect(titleNamesTag("పిల్ల K-17కి పాలు మాన్పించండి", "K-17")).toBe(true);
    expect(titleNamesTag("Move D-204 to Resting (D-204's kids stay)", "D-204")).toBe(true);
    expect(titleNamesTag("Wean kid K-17 into the kid pen", "K-1")).toBe(false);
    expect(titleNamesTag("Wean kid AK-17", "K-17")).toBe(false);
    expect(titleNamesTag("Check the limp", "G-12")).toBe(false);
    // Regular-expression characters in a tag are plain text.
    expect(titleNamesTag("Trim hooves of #7 (old tag)", "#7 (old tag)")).toBe(true);
    expect(titleNamesTag("Trim hooves of G.12", "G-12")).toBe(false);
    expect(titleNamesTag("Trim hooves of GX12", "G.12")).toBe(false);
  });

  it("names no action for a request the tablet cannot replay (an imported legacy one)", () => {
    expect(workerReceiptLabel(record({ path: "/api/finance/transactions", state: "review", reason: "unsupported" })))
      .toMatchObject({ kind: null, taskId: "op-1", title: null });
    expect(workerReceiptLabel(record({ path: "/api/tasks/77/verify", state: "review", reason: "unsupported" })))
      .toMatchObject({ kind: null, taskId: "77" });
  });
});
