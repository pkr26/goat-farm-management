/**
 * duties-11 independent tests (fe-worker-offline-9): what a saved action's
 * receipt says it is, read from whatever the device store holds.
 *
 * The store keeps what any build wrote, and anything a damaged or tampered
 * record holds, so the receipt must be safe in the direction that protects
 * the worker: an action with any sign of the offline page carries the
 * 'Recorded without sign-in' mark, Done or Skip always comes from the request
 * that will be sent, and a label is bounded again on every read.
 */

import { describe, expect, it } from "vitest";

import { MAX_RECEIPT_TITLE, type WorkerOperation } from "@/lib/worker-outbox";

import { titleNamesTag, workerReceiptLabel } from "./worker-receipts";

function record(extra: Record<string, unknown> = {}): WorkerOperation {
  return {
    id: "op-1", path: "/api/tasks/4821/complete", method: "POST", body: null, idempotencyKey: "key-1",
    queuedAt: Date.UTC(2026, 11, 14, 3, 30), sequence: 1, state: "pending", actorScope: "7", farmScope: "3",
    ...extra,
  } as WorkerOperation;
}

describe("duties-11 independent: the offline mark fails safe", () => {
  it("any sign of the offline page marks the action, whatever its origin field says", () => {
    // A board origin cannot hide an offline draft's reason or confirmation.
    expect(workerReceiptLabel(record({ origin: "board", state: "review", reason: "offline-untrusted" })).offlineDraft)
      .toBe(true);
    expect(workerReceiptLabel(record({ origin: "board", state: "sent", confirmedAt: 1 })).offlineDraft).toBe(true);
    // An offline origin is enough on its own, in every state.
    for (const state of ["pending", "review", "sent"] as const) {
      expect(workerReceiptLabel(record({ origin: "offline-draft", state })).offlineDraft, state).toBe(true);
    }
    // An unknown origin falls back to the reason and the confirmation.
    expect(workerReceiptLabel(record({ origin: "offline", state: "review", reason: "offline-untrusted" })).offlineDraft)
      .toBe(true);
    expect(workerReceiptLabel(record({ origin: "offline" })).offlineDraft).toBe(false);
  });

  it("a confirmed draft the server later refused is still marked", () => {
    expect(workerReceiptLabel(record({
      origin: "offline-draft", state: "review", reason: "conflict", status: 409, confirmedAt: 5,
      display: { title: "Spray the quarantine shed for ticks" },
    }))).toMatchObject({ kind: "complete", title: "Spray the quarantine shed for ticks", offlineDraft: true });
  });
});

describe("duties-11 independent: Done or Skip comes from the request", () => {
  it("a label that claims the other action, or reads like a receipt line, cannot change it", () => {
    const skip = record({
      path: "/api/tasks/77/skip", body: '{"reason":"x"}',
      display: { title: "Completed: Scrub the water troughs", kind: "complete" },
    });
    expect(workerReceiptLabel(skip)).toMatchObject({ kind: "skip", taskId: "77", title: "Completed: Scrub the water troughs" });
    const done = record({ display: { title: "Skipped", kind: "skip" } });
    expect(workerReceiptLabel(done).kind).toBe("complete");
  });

  it("only an exact duty action is Done or Skip; anything else claims neither", () => {
    for (const path of [
      "/api/tasks/77/complete/", "/api/tasks/77/completed", "/api/tasks/77/skip?x=1",
      "/api/tasks/abc/skip", "/api/tasks//complete", "/api/tasks/77/verify",
    ]) {
      expect(workerReceiptLabel(record({ path })).kind, path).toBeNull();
    }
  });
});

describe("duties-11 independent: the label is bounded again on every read", () => {
  it("a stored title longer than the limit, written by another build, is shortened for the receipt", () => {
    const label = workerReceiptLabel(record({ display: { title: `  ${"ఆ".repeat(MAX_RECEIPT_TITLE + 300)}  ` } }));
    expect(Array.from(label.title!)).toHaveLength(MAX_RECEIPT_TITLE);
    expect(label.title!.endsWith("…")).toBe(true);
  });

  it("a stored title is trimmed, and blank parts are dropped", () => {
    expect(workerReceiptLabel(record({
      display: { title: "\n  Scrub the water troughs \t", dueDate: "2026-12-14", animalTag: "  " },
    }))).toMatchObject({ title: "Scrub the water troughs", dueDate: "2026-12-14", animalTag: null });
  });

  it("a label with an unusable title shows neither its due date nor its tag", () => {
    for (const title of [undefined, null, "", "   ", 7, {}, ["Scrub"]]) {
      expect(workerReceiptLabel(record({ display: { title, dueDate: "2026-12-14", animalTag: "G-12" } })),
        JSON.stringify(title)).toMatchObject({ title: null, dueDate: null, animalTag: null, taskId: "4821" });
    }
  });
});

describe("duties-11 independent: whether the title already names the animal", () => {
  it("names it at the start, at the end, before punctuation or a Telugu ending, and in brackets", () => {
    expect(titleNamesTag("G-12 limps", "G-12")).toBe(true);
    expect(titleNamesTag("Check the limp of G-12.", "G-12")).toBe(true);
    expect(titleNamesTag("Check G-12, then G-13", "G-12")).toBe(true);
    expect(titleNamesTag("D-204ను విశ్రాంతి దొడ్డికి మార్చండి", "D-204")).toBe(true);
    expect(titleNamesTag("Trim hooves (G-12)", "G-12")).toBe(true);
  });

  it("does not count a longer tag, another letter case, or a tag inside a word", () => {
    expect(titleNamesTag("Wean kid K-170", "K-17")).toBe(false);
    expect(titleNamesTag("Wean kid XK-17", "K-17")).toBe(false);
    expect(titleNamesTag("Wean kid k-17", "K-17")).toBe(false);
    expect(titleNamesTag("Check the limp", "G-12")).toBe(false);
  });
});
