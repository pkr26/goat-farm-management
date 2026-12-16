/**
 * duties-09: dutyOutboxStates turns the shell's saved duties into one state
 * per duty card. A review the worker must resolve outranks a save waiting to
 * send, which outranks the weighing refusal the card's own Done retries,
 * which outranks a delivery the board has not caught up with; a delivery
 * before the board's read, and anything that is not a duty's Done or Skip,
 * gives no state.
 */

import { describe, expect, it } from "vitest";

import { dutyOutboxStates } from "@/lib/worker-outbox-context";
import type { WorkerOperation } from "@/lib/worker-outbox";

const READ_AT = 1_000_000;

function record(id: string, path: string, state: WorkerOperation["state"], extra: Partial<WorkerOperation> = {}): WorkerOperation {
  return {
    id, path, method: "POST", body: null, idempotencyKey: `key-${id}`, queuedAt: READ_AT - 5_000,
    state, actorScope: "7", farmScope: "3", ...extra,
  };
}

const never = () => false;

describe("dutyOutboxStates (duties-09)", () => {
  it("gives each duty's Done or Skip its state, keyed by the duty", () => {
    const states = dutyOutboxStates([
      record("a", "/api/tasks/11/complete", "pending"),
      record("b", "/api/tasks/12/skip", "review", { reason: "conflict", status: 409 }),
      record("c", "/api/tasks/13/complete", "sent", { settledAt: READ_AT + 1 }),
    ], READ_AT, never);

    expect(states.get(11)).toEqual({ kind: "pending" });
    expect(states.get(12)).toEqual({ kind: "review", retryable: false });
    expect(states.get(13)).toEqual({ kind: "sent" });
    expect(states.size).toBe(3);
  });

  it("treats a delivery the board's read already saw as history", () => {
    const states = dutyOutboxStates([
      record("before", "/api/tasks/21/complete", "sent", { settledAt: READ_AT - 1 }),
      record("same", "/api/tasks/22/complete", "sent", { settledAt: READ_AT }),
      record("unknown", "/api/tasks/23/complete", "sent"),
    ], READ_AT, never);

    expect(states.size).toBe(0);
  });

  it("marks only the review its predicate names as retryable", () => {
    const states = dutyOutboxStates([
      record("w", "/api/tasks/31/complete", "review", { reason: "conflict", status: 409, detail: "weights" }),
      record("x", "/api/tasks/32/complete", "review", { reason: "conflict", status: 409, detail: "other" }),
    ], READ_AT, (item) => item.detail === "weights");

    expect(states.get(31)).toEqual({ kind: "review", retryable: true });
    expect(states.get(32)).toEqual({ kind: "review", retryable: false });
  });

  it("ranks review over pending over a retryable review over sent, whatever the order", () => {
    const sent = record("s", "/api/tasks/41/complete", "sent", { settledAt: READ_AT + 1 });
    const retryable = record("r", "/api/tasks/41/complete", "review", { detail: "weights" });
    const pending = record("p", "/api/tasks/41/skip", "pending");
    const review = record("v", "/api/tasks/41/skip", "review", { detail: "refused" });
    const retry = (item: WorkerOperation) => item.detail === "weights";

    expect(dutyOutboxStates([sent, retryable], READ_AT, retry).get(41)).toEqual({ kind: "review", retryable: true });
    expect(dutyOutboxStates([retryable, sent], READ_AT, retry).get(41)).toEqual({ kind: "review", retryable: true });
    expect(dutyOutboxStates([pending, retryable], READ_AT, retry).get(41)).toEqual({ kind: "pending" });
    expect(dutyOutboxStates([retryable, pending, sent], READ_AT, retry).get(41)).toEqual({ kind: "pending" });
    expect(dutyOutboxStates([review, pending], READ_AT, retry).get(41)).toEqual({ kind: "review", retryable: false });
    expect(dutyOutboxStates([pending, review, retryable], READ_AT, retry).get(41)).toEqual({ kind: "review", retryable: false });
  });

  it("ignores saved requests that are not a duty's Done or Skip", () => {
    const states = dutyOutboxStates([
      record("legacy", "/api/animals/5/weight", "review", { reason: "unsupported" }),
      record("extra", "/api/tasks/51/complete/extra", "pending"),
      record("query", "/api/tasks/52/complete?x=1", "pending"),
    ], READ_AT, never);

    expect(states.size).toBe(0);
  });
});
