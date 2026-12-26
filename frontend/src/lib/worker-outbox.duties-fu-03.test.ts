/**
 * duties-fu-03: retryWorkerReviewReceiptFor, the duty card's own "Retry saved
 * action". The worker tablet tells the Mover to tap Done again once the
 * manager has entered the weigh sheet; that Done must reach the server with
 * the refused Done's original Idempotency-Key, while every other review
 * receipt keeps refusing a fresh action.
 */

import { IDBFactory } from "fake-indexeddb";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import {
  OutboxReviewRequiredError,
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  retryWorkerReviewReceiptFor,
  settleWorkerOperation,
  type WorkerOperation,
} from "@/lib/worker-outbox";

const scopes = { actorScope: "7", farmScope: "42" };
const PATH = "/api/tasks/61/complete";
const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
const weighingRefusal = (receipt: WorkerOperation) =>
  receipt.status === 409 && receipt.detail === DETAIL;

beforeEach(() => {
  vi.useRealTimers();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  localStorage.clear();
  setAccessToken("worker-token", 7);
  setCurrentFarmId("42");
});

async function refusedDone(detail = DETAIL, status = 409): Promise<WorkerOperation> {
  const operation = await persistWorkerOperation(PATH, undefined, scopes, { key: "refused-done-key" });
  await settleWorkerOperation(operation.id, "review", status === 409 ? "conflict" : "rejected", status, detail);
  return operation;
}

describe("retryWorkerReviewReceiptFor (duties-fu-03)", () => {
  it("puts the eligible receipt back to send with its original key, and a fresh Done is refused until then", async () => {
    const operation = await refusedDone();
    // Without the card's retry, the outbox still refuses a fresh Done.
    await expect(persistWorkerOperation(PATH, undefined, scopes, { key: "fresh-key" }))
      .rejects.toBeInstanceOf(OutboxReviewRequiredError);

    const retried = await retryWorkerReviewReceiptFor(currentRequestScope()!, PATH, weighingRefusal);

    expect(retried).toMatchObject({
      id: operation.id,
      idempotencyKey: "refused-done-key",
      sequence: operation.sequence,
      state: "pending",
      body: null,
    });
    expect(retried?.status).toBeUndefined();
    expect(retried?.detail).toBeUndefined();
    expect(retried?.lastRetriedAt).toEqual(expect.any(Number));
    const stored = await readWorkerOutbox(scopes);
    expect(stored).toHaveLength(1);
    expect(stored[0]).toMatchObject({ id: operation.id, state: "pending", idempotencyKey: "refused-done-key" });
  });

  it.each([
    ["another 409", "Task is not pending", 409],
    ["a 422 with the weighing words", DETAIL, 422],
  ])("leaves %s for review", async (_label, detail, status) => {
    const operation = await refusedDone(detail, status);

    expect(await retryWorkerReviewReceiptFor(currentRequestScope()!, PATH, weighingRefusal)).toBeNull();

    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({
      id: operation.id, state: "review", status, detail,
    });
  });

  // duties-02: matched by the path alone. Each tap's body carries its own
  // moment, so the receipt of an earlier Done never has the new tap's body;
  // the receipt's saved body is the one retried.
  it("matches only the same path (the same duty's Done)", async () => {
    await refusedDone();
    const scope = currentRequestScope()!;

    expect(await retryWorkerReviewReceiptFor(scope, "/api/tasks/62/complete", weighingRefusal)).toBeNull();
    expect(await retryWorkerReviewReceiptFor(scope, "/api/tasks/61/skip", weighingRefusal)).toBeNull();
    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({ state: "review" });
  });

  it("never matches an offline draft, which needs the original worker's confirmation", async () => {
    const draft = await persistOfflineWorkerDraft(PATH, undefined, scopes);

    expect(await retryWorkerReviewReceiptFor(currentRequestScope()!, PATH, () => true)).toBeNull();

    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({
      id: draft.id, state: "review", reason: "offline-untrusted",
    });
  });

  it("never touches another worker's receipt", async () => {
    await refusedDone();
    setAccessToken("other-worker", 8);

    expect(await retryWorkerReviewReceiptFor(currentRequestScope()!, PATH, weighingRefusal)).toBeNull();

    setAccessToken("worker-token", 7);
    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({ state: "review", detail: DETAIL });
  });

  it("refuses a scope that changed after the tap", async () => {
    await refusedDone();
    const staleScope = currentRequestScope()!;
    setCurrentFarmId("43");
    setCurrentFarmId("42");

    await expect(retryWorkerReviewReceiptFor(staleScope, PATH, weighingRefusal))
      .rejects.toMatchObject({ name: "AbortError" });
    expect((await readWorkerOutbox(scopes))[0]).toMatchObject({ state: "review", detail: DETAIL });
  });
});
