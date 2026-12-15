/**
 * platform-01: the tablet honours the write limit's 429 without dropping or
 * duplicating a duty.
 *
 * The server used to refuse every keyed save of an account past 1,000 in a
 * week with 409 STANDING_QUOTA_CONFLICT, and the outbox turned each refused
 * duty into a "needs review" receipt, so nothing synced. The limit is now a
 * write rate answered with 429 RATE_LIMITED, reason TOO_MANY_SAVES and
 * Retry-After: the drain stops at the first refusal, keeps every duty pending
 * with its original key, sends nothing before Retry-After has passed, and
 * then sends each duty exactly once, in order.
 */

import { IDBFactory } from "fake-indexeddb";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { server } from "@/test/msw-server";

import {
  clearWorkerOutboxBackoff,
  drainWorkerOutbox,
  persistWorkerOperation,
  readWorkerOutbox,
} from "./worker-outbox";

const own = { actorScope: "7", farmScope: "3" };
const THROTTLE_BODY = {
  detail:
    "This account made more than 2000 protected saves on this farm in the last hour; nothing was saved — retry in 12 minutes",
  code: "RATE_LIMITED",
  reason: "TOO_MANY_SAVES",
  params: { minutes: 12 },
};
const RETRY_AFTER = 690;

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-12T03:00:00Z"));
  localStorage.clear();
  clearWorkerOutboxBackoff();
  setAccessToken("tablet-worker", 7);
  setCurrentFarmId("3");
});

afterEach(() => {
  clearWorkerOutboxBackoff();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("a write-limit 429 while the tablet drains its saved duties", () => {
  it("keeps every duty pending, waits Retry-After, then sends each once with its key", async () => {
    const started = Date.now();
    const wire: Array<{ path: string; key: string | null }> = [];
    let throttled = true;
    server.use(
      http.post("/api/tasks/:id/:action", ({ request }) => {
        wire.push({
          path: new URL(request.url).pathname,
          key: request.headers.get("Idempotency-Key"),
        });
        return throttled
          ? HttpResponse.json(THROTTLE_BODY, {
              status: 429,
              headers: { "Retry-After": String(RETRY_AFTER) },
            })
          : HttpResponse.json({ id: 1, status: "DONE" });
      }),
    );
    const first = await persistWorkerOperation("/api/tasks/41/complete", undefined, own);
    const second = await persistWorkerOperation("/api/tasks/42/skip", '{"reason":"rain"}', own);
    const third = await persistWorkerOperation("/api/tasks/43/complete", undefined, own);

    await expect(drainWorkerOutbox(own, currentRequestScope)).resolves.toEqual({
      replayed: 0,
      rejected: 0,
      remaining: 3,
    });
    // The drain stopped at the first refusal: the same account's other duties
    // would meet the same limit.
    expect(wire).toEqual([{ path: "/api/tasks/41/complete", key: first.idempotencyKey }]);
    const held = await readWorkerOutbox(own);
    expect(held.map((item) => [item.id, item.state])).toEqual([
      [first.id, "pending"],
      [second.id, "pending"],
      [third.id, "pending"],
    ]);
    // Never a review receipt, and no refusal kept on the device.
    for (const item of held) {
      expect(item.reason).toBeUndefined();
      expect(item.status).toBeUndefined();
      expect(item.detail).toBeUndefined();
    }

    // Nothing is sent before Retry-After has passed, however often the
    // tablet wakes the drain (focus, online, its 30-second poll).
    throttled = false;
    vi.setSystemTime(started + RETRY_AFTER * 1000 - 1);
    for (let wake = 0; wake < 3; wake++) {
      await expect(drainWorkerOutbox(own, currentRequestScope)).resolves.toEqual({
        replayed: 0,
        rejected: 0,
        remaining: 3,
      });
    }
    expect(wire).toHaveLength(1);

    vi.setSystemTime(started + RETRY_AFTER * 1000);
    await expect(drainWorkerOutbox(own, currentRequestScope)).resolves.toEqual({
      replayed: 3,
      rejected: 0,
      remaining: 0,
    });
    expect(wire).toEqual([
      { path: "/api/tasks/41/complete", key: first.idempotencyKey },
      { path: "/api/tasks/41/complete", key: first.idempotencyKey },
      { path: "/api/tasks/42/skip", key: second.idempotencyKey },
      { path: "/api/tasks/43/complete", key: third.idempotencyKey },
    ]);
    expect((await readWorkerOutbox(own)).map((item) => item.state)).toEqual(["sent", "sent", "sent"]);

    // A later wake sends nothing again.
    await drainWorkerOutbox(own, currentRequestScope);
    expect(wire).toHaveLength(4);
  });

  it("an hour-long wait is honoured in full", async () => {
    const started = Date.now();
    let sends = 0;
    let throttled = true;
    server.use(
      http.post("/api/tasks/:id/complete", () => {
        sends += 1;
        return throttled
          ? HttpResponse.json({ ...THROTTLE_BODY, params: { minutes: 60 } }, {
              status: 429,
              headers: { "Retry-After": "3600" },
            })
          : HttpResponse.json({ id: 1, status: "DONE" });
      }),
    );
    const saved = await persistWorkerOperation("/api/tasks/41/complete", undefined, own);
    await drainWorkerOutbox(own, currentRequestScope);
    throttled = false;
    vi.setSystemTime(started + 3599_000);
    await drainWorkerOutbox(own, currentRequestScope);
    expect(sends).toBe(1);
    await expect(readWorkerOutbox(own)).resolves.toMatchObject([{ id: saved.id, state: "pending" }]);
    vi.setSystemTime(started + 3600_000);
    await drainWorkerOutbox(own, currentRequestScope);
    expect(sends).toBe(2);
    await expect(readWorkerOutbox(own)).resolves.toMatchObject([{ id: saved.id, state: "sent" }]);
  });
});
