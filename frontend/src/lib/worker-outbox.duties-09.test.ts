/**
 * duties-09 (fe-worker-offline-7) at the outbox: every run of the shell's
 * outbox worker tells the shell what started it and what its drain did, so
 * the shell refreshes the duty board after the queued duties were sent,
 * never before. Rider from tab-fu-07: inside the drain's lease each saved
 * duty is read again just before it is sent, and one that is no longer
 * pending (the board settled it as needing review, or the worker dismissed
 * it) is never resent automatically.
 */

import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import {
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
} from "@/lib/worker-outbox";

const scopes = { actorScope: "7", farmScope: "42" };

let online = true;

beforeEach(() => {
  vi.useRealTimers();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  localStorage.clear();
  clearWorkerOutboxBackoff();
  setAccessToken("worker-token", 7);
  setCurrentFarmId("42");
  online = true;
  vi.spyOn(window.navigator, "onLine", "get").mockImplementation(() => online);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function runs(onChange: ReturnType<typeof vi.fn>): OutboxRun[] {
  return onChange.mock.calls.map((call) => call[1] as OutboxRun);
}

describe("startWorkerOutbox reports each run's trigger and drain (duties-09)", () => {
  it("hands the shell the records with the drain's summary and what started the run", async () => {
    await persistWorkerOperation("/api/tasks/1/complete", undefined, scopes, { key: "queued-key" });
    const fetch = vi.fn<typeof globalThis.fetch>().mockImplementation(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    const onChange = vi.fn();
    const onError = vi.fn();
    const stop = startWorkerOutbox(currentRequestScope, onChange, onError);
    try {
      await vi.waitFor(() => expect(runs(onChange)).toContainEqual({
        trigger: "mount", drain: { replayed: 1, rejected: 0, remaining: 0 },
      }));
      expect(onChange).toHaveBeenCalledWith(
        [expect.objectContaining({ state: "sent", idempotencyKey: "queued-key" })],
        { trigger: "mount", drain: { replayed: 1, rejected: 0, remaining: 0 } },
      );

      for (const [event, trigger] of [
        ["online", "online"], ["focus", "focus"], ["herdly:worker-outbox", "change"],
      ] as const) {
        onChange.mockClear();
        window.dispatchEvent(new Event(event));
        await vi.waitFor(() => expect(runs(onChange)).toContainEqual({
          trigger, drain: { replayed: 0, rejected: 0, remaining: 0 },
        }));
      }
      expect(onError).not.toHaveBeenCalled();
      expect(fetch).toHaveBeenCalledTimes(1);
    } finally { stop(); }
  });

  it("names the 30-second poll as the trigger", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const onChange = vi.fn();
    const stop = startWorkerOutbox(currentRequestScope, onChange, vi.fn());
    try {
      await vi.waitFor(() => expect(runs(onChange).map((run) => run.trigger)).toContain("mount"));
      onChange.mockClear();
      await vi.advanceTimersByTimeAsync(30_000);
      await vi.waitFor(() => expect(runs(onChange)).toContainEqual({
        trigger: "poll", drain: { replayed: 0, rejected: 0, remaining: 0 },
      }));
    } finally { stop(); }
  });

  it("reports no drain when the run could not send: offline, or replay held back", async () => {
    await persistWorkerOperation("/api/tasks/1/complete", undefined, scopes);
    const fetch = vi.fn<typeof globalThis.fetch>();
    vi.stubGlobal("fetch", fetch);
    online = false;
    const offline = vi.fn();
    const stopOffline = startWorkerOutbox(currentRequestScope, offline, vi.fn());
    try {
      await vi.waitFor(() => expect(offline).toHaveBeenCalledWith(
        [expect.objectContaining({ state: "pending" })], { trigger: "mount", drain: null },
      ));
    } finally { stopOffline(); }

    online = true;
    const gated = vi.fn();
    const stopGated = startWorkerOutbox(currentRequestScope, gated, vi.fn(), () => false);
    try {
      await vi.waitFor(() => expect(gated).toHaveBeenCalledWith(
        [expect.objectContaining({ state: "pending" })], { trigger: "mount", drain: null },
      ));
    } finally { stopGated(); }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("tells the shell which run failed, so a failed reconnect run can still refresh the board", async () => {
    vi.stubGlobal("indexedDB", undefined);
    const onError = vi.fn();
    const stop = startWorkerOutbox(currentRequestScope, vi.fn(), onError);
    try {
      await vi.waitFor(() => expect(onError).toHaveBeenCalledWith("mount"));
      window.dispatchEvent(new Event("online"));
      await vi.waitFor(() => expect(onError).toHaveBeenCalledWith("online"));
    } finally { stop(); }
  });
});

describe("the board refreshes after a drain that changed something on the server, and on reconnect (duties-09)", () => {
  const drain = (replayed: number, rejected: number) => ({ replayed, rejected, remaining: 0 });

  it.each<[string, OutboxRun, boolean]>([
    ["a drain that sent a saved duty", { trigger: "change", drain: drain(1, 0) }, true],
    ["a drain the server refused", { trigger: "focus", drain: drain(0, 1) }, true],
    ["a reconnect that sent nothing", { trigger: "online", drain: drain(0, 0) }, true],
    ["a reconnect that could not drain", { trigger: "online", drain: null }, true],
    ["a poll that sent a saved duty", { trigger: "poll", drain: drain(2, 0) }, true],
    ["an idle poll", { trigger: "poll", drain: drain(0, 0) }, false],
    ["an offline poll", { trigger: "poll", drain: null }, false],
    ["the mount run with nothing saved", { trigger: "mount", drain: drain(0, 0) }, false],
    ["a change that sent nothing", { trigger: "change", drain: drain(0, 0) }, false],
  ])("%s: %s", (_case, run, refresh) => {
    expect(shouldRefreshBoardAfter(run)).toBe(refresh);
  });
});

describe("the drain re-reads each saved duty inside its lease (tab-fu-07 rider on duties-09)", () => {
  it("never resends a duty the board settled as needing review while the drain was running", async () => {
    const first = await persistWorkerOperation("/api/tasks/1/complete", undefined, scopes, { key: "first-key" });
    const second = await persistWorkerOperation("/api/tasks/2/complete", undefined, scopes, { key: "second-key" });
    const sent: string[] = [];
    const send = vi.fn(async (operation: WorkerOperation) => {
      sent.push(operation.idempotencyKey);
      // While the drain sends the first duty, the board's own Done of the
      // second one comes back refused (the weighing round has no weights).
      if (operation.id === first.id) {
        await settleWorkerOperation(second.id, "review", "conflict", 409, "Record the weights first");
      }
      return {};
    });

    expect(await drainWorkerOutbox(scopes, () => scopes, send)).toEqual({ replayed: 1, rejected: 0, remaining: 1 });
    expect(sent).toEqual(["first-key"]);
    const records = await readWorkerOutbox(scopes);
    expect(records.find((record) => record.id === second.id)).toMatchObject({
      state: "review", status: 409, idempotencyKey: "second-key",
    });
  });

  it("never sends a saved duty the worker dismissed while the drain was running", async () => {
    const first = await persistWorkerOperation("/api/tasks/1/complete", undefined, scopes, { key: "first-key" });
    const second = await persistWorkerOperation("/api/tasks/2/skip", '{"reason":"x"}', scopes, { key: "second-key" });
    await settleWorkerOperation(second.id, "review", "rejected", 422);
    expect(await resolveWorkerReviewReceipt(currentRequestScope()!, second.id, "retry")).toBe(true);
    const send = vi.fn(async (operation: WorkerOperation) => {
      if (operation.id === first.id) {
        await settleWorkerOperation(second.id, "review", "rejected", 422);
        expect(await resolveWorkerReviewReceipt(currentRequestScope()!, second.id, "dismiss")).toBe(true);
      }
      return {};
    });

    expect(await drainWorkerOutbox(scopes, () => scopes, send)).toEqual({ replayed: 1, rejected: 0, remaining: 0 });
    expect(send).toHaveBeenCalledTimes(1);
    expect((await readWorkerOutbox(scopes)).map((record) => record.id)).toEqual([first.id]);
  });

  it("does not send a duty another tab already delivered", async () => {
    const first = await persistWorkerOperation("/api/tasks/1/complete", undefined, scopes, { key: "first-key" });
    const second = await persistWorkerOperation("/api/tasks/2/complete", undefined, scopes, { key: "second-key" });
    const send = vi.fn(async (operation: WorkerOperation) => {
      if (operation.id === first.id) await settleWorkerOperation(second.id, "sent");
      return {};
    });

    expect(await drainWorkerOutbox(scopes, () => scopes, send)).toEqual({ replayed: 1, rejected: 0, remaining: 0 });
    expect(send.mock.calls.map(([operation]) => operation.idempotencyKey)).toEqual(["first-key"]);
  });

  it("still sends every duty that stays pending, with its own key, in order", async () => {
    await persistWorkerOperation("/api/tasks/1/complete", undefined, scopes, { key: "first-key" });
    await persistWorkerOperation("/api/tasks/2/skip", '{"reason":"x"}', scopes, { key: "second-key" });
    const send = vi.fn<(operation: WorkerOperation) => Promise<unknown>>(async () => ({}));

    expect(await drainWorkerOutbox(scopes, () => scopes, send)).toEqual({ replayed: 2, rejected: 0, remaining: 0 });
    expect(send.mock.calls.map(([operation]) => operation.idempotencyKey)).toEqual(["first-key", "second-key"]);
  });
});
