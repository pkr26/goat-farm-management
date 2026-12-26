/**
 * grp-duties-1 (duties-09), independent tester, round 1: the outbox side of
 * "the board reloads after the outbox, never before it".
 *
 * - a run reports what its drain did: one Done accepted and one refused in
 *   the same reconnect run is { replayed: 1, rejected: 1 }, and the board
 *   reloads after it;
 * - a write-limit 429 is not a refusal: it leaves the Done pending, and the
 *   polls held back by its Retry-After reload nothing;
 * - the tab-fu-07 rider: the drain reads each saved duty again inside its
 *   lease just before sending it, so a Done the board had refused that the
 *   worker then retried is sent (once, with its own key), and a drain that
 *   lost its lease to another tab mid-way stops instead of sending on.
 *
 * Time is pinned (the outbox stamps every save with Date.now()).
 */

import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { server } from "@/test/msw-server";

import {
  WORKER_OUTBOX_DB,
  clearWorkerOutboxBackoff,
  drainWorkerOutbox,
  persistWorkerOperation,
  readWorkerOutbox,
  resolveWorkerReviewReceipt,
  settleWorkerOperation,
  shouldRefreshBoardAfter,
  startWorkerOutbox,
  type OutboxRun,
  type WorkerOperation,
} from "./worker-outbox";

const own = { actorScope: "7", farmScope: "3" };
const NOW = new Date("2026-12-16T04:30:00Z");

let online = true;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  localStorage.clear();
  clearWorkerOutboxBackoff();
  setAccessToken("tablet-worker", 7);
  setCurrentFarmId("3");
  online = true;
  vi.spyOn(window.navigator, "onLine", "get").mockImplementation(() => online);
});

afterEach(() => {
  clearWorkerOutboxBackoff();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.clear();
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function runsOf(onChange: ReturnType<typeof vi.fn>): OutboxRun[] {
  return onChange.mock.calls.map((call) => call[1] as OutboxRun);
}

/** Writes the drain lease of this worker and farm as another tab holds it. */
async function holdLeaseElsewhere(owner: string, expires: number): Promise<void> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(WORKER_OUTBOX_DB, 1);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction("meta", "readwrite");
      tx.objectStore("meta").put({ key: `drain:${own.actorScope}:${own.farmScope}`, owner, expires });
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } finally { db.close(); }
}

describe("a reconnect run reports what its drain did (duties-09)", () => {
  it("one Done accepted and one refused in the same run: { replayed: 1, rejected: 1 }, and the board reloads after it", async () => {
    const keys: string[] = [];
    server.use(
      http.post("/api/tasks/:id/complete", ({ params, request }) => {
        keys.push(request.headers.get("Idempotency-Key") ?? "");
        return Number(params.id) === 62
          ? HttpResponse.json({ detail: "Task is not pending" }, { status: 409 })
          : HttpResponse.json({ id: Number(params.id), status: "DONE" });
      }),
    );
    online = false;
    await persistWorkerOperation("/api/tasks/61/complete", undefined, own, { key: "first-key" });
    await persistWorkerOperation("/api/tasks/62/complete", undefined, own, { key: "second-key" });
    const onChange = vi.fn();
    const onError = vi.fn();
    const stop = startWorkerOutbox(currentRequestScope, onChange, onError);
    try {
      await vi.waitFor(() => expect(runsOf(onChange)).toContainEqual({ trigger: "mount", drain: null }));
      online = true;
      window.dispatchEvent(new Event("online"));
      await vi.waitFor(() => expect(runsOf(onChange)).toContainEqual({
        trigger: "online", drain: { replayed: 1, rejected: 1, remaining: 1 },
      }));
      const run = runsOf(onChange).find((item) => item.trigger === "online");
      expect(run !== undefined && shouldRefreshBoardAfter(run)).toBe(true);
      expect(keys).toEqual(["first-key", "second-key"]);
      const saved = await readWorkerOutbox(own);
      expect(saved.map((item) => [item.path, item.state])).toEqual([
        ["/api/tasks/61/complete", "sent"], ["/api/tasks/62/complete", "review"],
      ]);
      expect(onError).not.toHaveBeenCalled();
    } finally { stop(); }
  });

  it("a write-limit 429 is not a refusal: the Done stays pending, and a run held back by its Retry-After reloads nothing", async () => {
    let sends = 0;
    server.use(
      http.post("/api/tasks/:id/complete", () => {
        sends += 1;
        return HttpResponse.json(
          { detail: "Too many saves", code: "RATE_LIMITED", reason: "TOO_MANY_SAVES" },
          { status: 429, headers: { "Retry-After": "120" } },
        );
      }),
    );
    await persistWorkerOperation("/api/tasks/63/complete", undefined, own, { key: "throttled-key" });

    const first = await drainWorkerOutbox(own, currentRequestScope);
    expect(first).toEqual({ replayed: 0, rejected: 0, remaining: 1 });
    expect(sends).toBe(1);
    // An idle poll inside the backoff: nothing sent, nothing to reload.
    const held = await drainWorkerOutbox(own, currentRequestScope);
    expect(held).toEqual({ replayed: 0, rejected: 0, remaining: 1 });
    expect(sends).toBe(1);
    expect(shouldRefreshBoardAfter({ trigger: "poll", drain: held })).toBe(false);
    expect(shouldRefreshBoardAfter({ trigger: "focus", drain: held })).toBe(false);
    expect(await readWorkerOutbox(own)).toMatchObject([{ state: "pending", idempotencyKey: "throttled-key" }]);
  });
});

describe("the drain reads each saved duty again inside its lease (tab-fu-07 rider)", () => {
  it("a Done the board had refused and the worker then retried, before the drain reached it, is sent once with its own key", async () => {
    const first = await persistWorkerOperation("/api/tasks/71/complete", undefined, own, { key: "first-key" });
    const second = await persistWorkerOperation("/api/tasks/72/complete", undefined, own, { key: "second-key" });
    const sent: string[] = [];
    const send = vi.fn(async (operation: WorkerOperation) => {
      sent.push(operation.idempotencyKey);
      if (operation.id === first.id) {
        // The board's own Done of the second duty was refused meanwhile, and
        // the worker retried it from the saved-duties panel.
        await settleWorkerOperation(second.id, "review", "conflict", 409, "Task is busy");
        const scope = currentRequestScope();
        if (scope === null) throw new Error("no scope");
        expect(await resolveWorkerReviewReceipt(scope, second.id, "retry")).toBe(true);
      }
      return {};
    });

    expect(await drainWorkerOutbox(own, () => own, send)).toEqual({ replayed: 2, rejected: 0, remaining: 0 });
    expect(sent).toEqual(["first-key", "second-key"]);
    expect((await readWorkerOutbox(own)).map((item) => item.state)).toEqual(["sent", "sent"]);
  });

  it("a drain that lost its lease to another tab mid-way stops: the next saved duty stays pending, unsent", async () => {
    const first = await persistWorkerOperation("/api/tasks/73/complete", undefined, own, { key: "first-key" });
    await persistWorkerOperation("/api/tasks/74/complete", undefined, own, { key: "second-key" });
    const sent: string[] = [];
    const send = vi.fn(async (operation: WorkerOperation) => {
      sent.push(operation.idempotencyKey);
      // Another tab took the lease over (this one looked stalled to it).
      if (operation.id === first.id) await holdLeaseElsewhere("other-tab", Date.now() + 60_000);
      return {};
    });

    expect(await drainWorkerOutbox(own, () => own, send)).toEqual({ replayed: 1, rejected: 0, remaining: 1 });
    expect(sent).toEqual(["first-key"]);
    expect(await readWorkerOutbox(own)).toMatchObject([
      { idempotencyKey: "first-key", state: "sent" },
      { idempotencyKey: "second-key", state: "pending" },
    ]);
  });

  it("a saved Done that went past the 72-hour review window while the drain ran is set aside for review, not sent", async () => {
    const first = await persistWorkerOperation("/api/tasks/75/complete", undefined, own, { key: "first-key" });
    await persistWorkerOperation("/api/tasks/76/complete", undefined, own, { key: "old-key" });
    const sent: string[] = [];
    const send = vi.fn(async (operation: WorkerOperation) => {
      sent.push(operation.idempotencyKey);
      // A very slow first send: by the time it answers the second save is
      // past the review window.
      if (operation.id === first.id) vi.setSystemTime(new Date(NOW.getTime() + 72 * 60 * 60 * 1000));
      return {};
    });

    expect(await drainWorkerOutbox(own, () => own, send)).toEqual({ replayed: 1, rejected: 1, remaining: 1 });
    expect(sent).toEqual(["first-key"]);
    expect(await readWorkerOutbox(own)).toMatchObject([
      { idempotencyKey: "first-key", state: "sent" },
      { idempotencyKey: "old-key", state: "review", reason: "stale-or-unsupported" },
    ]);
  });
});
