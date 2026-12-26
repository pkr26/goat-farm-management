/**
 * duties-02 (x-time-money-units-4, fe-worker-offline-10): a Done or Skip saved
 * on the tablet carries the moment it was tapped (or recorded as an offline
 * draft) in its body, `performed_at`, so the server dates the work then and
 * not on the day the saved action reaches it. The body is built once and
 * saved with the action; every retry sends those same bytes under the
 * action's one Idempotency-Key. A second tap on the same duty, even the next
 * day, gets the saved action back: the outbox matches an unsent action by its
 * duty and Done/Skip (the path), never by the body, which differs on every tap.
 */

import { IDBFactory } from "fake-indexeddb";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import {
  OutboxReviewRequiredError,
  clearWorkerOutboxBackoff,
  drainWorkerOutbox,
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  retryWorkerReviewReceiptFor,
  settleWorkerOperation,
  workerActionBody,
  type WorkerOperation,
} from "@/lib/worker-outbox";

const SCOPES = { actorScope: "7", farmScope: "3" };
const DONE = "/api/tasks/61/complete";
const SKIP = "/api/tasks/61/skip";
/** 18:00 in Nizamabad on 14 Dec 2026, when the Mover weaned the litter. */
const EVENING = new Date("2026-12-14T12:30:00.000Z");
/** 08:10 the next morning, when he taps Done again, signal back. */
const NEXT_MORNING = new Date("2026-12-15T02:40:00.000Z");
const doneAt = (at: Date) => JSON.stringify({ performed_at: at.toISOString() });

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  localStorage.clear();
  clearWorkerOutboxBackoff();
  setAccessToken("worker-token", 7);
  setCurrentFarmId("3");
});

describe("workerActionBody", () => {
  it("a Done carries the moment of the tap, a Skip its reason too, and nothing else", () => {
    expect(workerActionBody("complete", EVENING)).toBe('{"performed_at":"2026-12-14T12:30:00.000Z"}');
    expect(workerActionBody("skip", EVENING, "టాబ్లెట్‌లో దాటవేశారు")).toBe(
      '{"reason":"టాబ్లెట్‌లో దాటవేశారు","performed_at":"2026-12-14T12:30:00.000Z"}',
    );
    // Byte-stable: the same tap always gives the same bytes, so every retry
    // of the saved action matches the request its key was first sent with.
    expect(workerActionBody("skip", new Date(EVENING.getTime()), "x")).toBe(workerActionBody("skip", EVENING, "x"));
  });

  it.each([
    ["an invalid clock", new Date(Number.NaN)],
    ["a clock past year 9999", new Date(Date.UTC(10_000, 0, 1))],
    ["a clock before year 1", new Date(Date.UTC(-1, 0, 1))],
  ])("%s sends no time, which the server reads as 'date it on arrival'", (_label, at) => {
    expect(workerActionBody("complete", at)).toBe("{}");
    expect(workerActionBody("skip", at, "Rain")).toBe('{"reason":"Rain"}');
  });
});

describe("one saved action per duty and Done/Skip (duties-02)", () => {
  it("a second tap the next day gets the saved Done back, with its own body, moment and key", async () => {
    const first = await persistWorkerOperation(DONE, doneAt(EVENING), SCOPES, { key: "evening-key" });

    const again = await persistWorkerOperation(DONE, doneAt(NEXT_MORNING), SCOPES, { key: "morning-key" });

    expect(again.id).toBe(first.id);
    expect(again).toMatchObject({ idempotencyKey: "evening-key", body: doneAt(EVENING), state: "pending" });
    const stored = await readWorkerOutbox(SCOPES);
    expect(stored).toHaveLength(1);
    expect(stored[0]).toMatchObject({ id: first.id, body: doneAt(EVENING), idempotencyKey: "evening-key" });
  });

  it("a Done kept for review refuses a second tap whatever its moment; nothing new is saved", async () => {
    const first = await persistWorkerOperation(DONE, doneAt(EVENING), SCOPES, { key: "evening-key" });
    await settleWorkerOperation(first.id, "review", "conflict", 409, "Task is not pending");

    await expect(persistWorkerOperation(DONE, doneAt(NEXT_MORNING), SCOPES, { key: "morning-key" }))
      .rejects.toBeInstanceOf(OutboxReviewRequiredError);

    expect(await readWorkerOutbox(SCOPES)).toEqual([
      expect.objectContaining({ id: first.id, state: "review", body: doneAt(EVENING) }),
    ]);
  });

  it("an offline draft of the duty refuses the board's tap: the draft waits for its worker's word", async () => {
    await persistOfflineWorkerDraft(DONE, doneAt(EVENING), SCOPES);

    await expect(persistWorkerOperation(DONE, doneAt(NEXT_MORNING), SCOPES))
      .rejects.toBeInstanceOf(OutboxReviewRequiredError);
    expect(await readWorkerOutbox(SCOPES)).toHaveLength(1);
  });

  it("a Done and a Skip of one duty are two actions; another duty's Done is its own", async () => {
    await persistWorkerOperation(DONE, doneAt(EVENING), SCOPES);
    await persistWorkerOperation(SKIP, workerActionBody("skip", EVENING, "Rain"), SCOPES);
    await persistWorkerOperation("/api/tasks/62/complete", doneAt(EVENING), SCOPES);
    // Another worker on the same tablet keeps their own.
    await persistWorkerOperation(DONE, doneAt(NEXT_MORNING), { actorScope: "8", farmScope: "3" });

    expect((await readWorkerOutbox(SCOPES)).map((record) => record.path)).toEqual([
      DONE, SKIP, "/api/tasks/62/complete",
    ]);
    expect(await readWorkerOutbox({ actorScope: "8", farmScope: "3" })).toEqual([
      expect.objectContaining({ path: DONE, body: doneAt(NEXT_MORNING) }),
    ]);
  });

  it("a sent Done does not stand in for a new one (a duty sent back and redone)", async () => {
    const first = await persistWorkerOperation(DONE, doneAt(EVENING), SCOPES, { key: "first" });
    await settleWorkerOperation(first.id, "sent");

    const redo = await persistWorkerOperation(DONE, doneAt(NEXT_MORNING), SCOPES, { key: "redo" });

    expect(redo.id).not.toBe(first.id);
    expect(redo).toMatchObject({ idempotencyKey: "redo", body: doneAt(NEXT_MORNING), state: "pending" });
  });
});

describe("delivery keeps the moment the work was done", () => {
  it("the outbox sends the saved body, with its moment, under the action's key the next morning", async () => {
    const wire: Array<{ path: string; body: unknown; key: string | null }> = [];
    await persistWorkerOperation(DONE, doneAt(EVENING), SCOPES, { key: "evening-key" });
    await persistWorkerOperation(SKIP.replace("61", "63"), workerActionBody("skip", EVENING, "Rain"), SCOPES, {
      key: "skip-key",
    });

    const drained = await drainWorkerOutbox(SCOPES, currentRequestScope, async (operation: WorkerOperation) => {
      wire.push({
        path: operation.path,
        body: operation.body === null ? null : JSON.parse(operation.body),
        key: operation.idempotencyKey,
      });
    });

    expect(drained).toMatchObject({ replayed: 2, rejected: 0, remaining: 0 });
    expect(wire).toEqual([
      { path: DONE, body: { performed_at: EVENING.toISOString() }, key: "evening-key" },
      { path: "/api/tasks/63/skip", body: { reason: "Rain", performed_at: EVENING.toISOString() }, key: "skip-key" },
    ]);
  });

  it("the weighing round's Done tapped again retries the refused Done with its first body and key", async () => {
    const refused = await persistWorkerOperation(DONE, doneAt(EVENING), SCOPES, { key: "evening-key" });
    await settleWorkerOperation(refused.id, "review", "conflict", 409, "Record the weights first");

    // The next morning's tap brings another body; the receipt is the same
    // duty's Done, matched by its path, and keeps the body its key was sent with.
    const retried = await retryWorkerReviewReceiptFor(currentRequestScope()!, DONE, () => true);

    expect(retried).toMatchObject({
      id: refused.id, state: "pending", idempotencyKey: "evening-key", body: doneAt(EVENING),
    });
  });
});
