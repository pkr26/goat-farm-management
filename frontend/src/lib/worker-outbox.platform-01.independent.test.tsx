/**
 * platform-01, independent tester: the tablet's queue and the write limit.
 *
 * The server's write limit answers a fresh duty save with 429, code
 * RATE_LIMITED, reason TOO_MANY_SAVES, params.minutes and Retry-After, and
 * a replay of a committed save is never limited. The implementer pins a
 * refusal of the FIRST queued duty. These cases aim at the rest:
 * - a refusal in the MIDDLE of a drain: the duty already delivered is never
 *   sent again, the refused one and those behind it stay pending with their
 *   keys and bodies, nothing goes before Retry-After, then each goes once,
 *   in order, byte for byte as queued;
 * - a 429 whose Retry-After is missing, malformed or over an hour still
 *   waits a bounded time (30 s floor, 3600 s ceiling), never hammering and
 *   never stalling forever;
 * - the wait is the session's: ending the shift clears it, so the next
 *   worker on the tablet (another account, another limit) is not held back,
 *   and the first worker's saved duties stay on the device untouched.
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

const ravi = { actorScope: "7", farmScope: "3" };
const lakshmi = { actorScope: "8", farmScope: "3" };
const START = new Date("2026-12-12T03:00:00Z").getTime();

function throttle(minutes: number, retryAfter: string | null) {
  return HttpResponse.json(
    {
      detail:
        "This account made more than 2000 protected saves on this farm in the last hour; " +
        `nothing was saved — retry in ${minutes} minutes`,
      code: "RATE_LIMITED",
      reason: "TOO_MANY_SAVES",
      params: { minutes },
    },
    { status: 429, headers: retryAfter === null ? {} : { "Retry-After": retryAfter } },
  );
}

type Sent = { path: string; key: string | null; body: string };

function recordWire(answer: (sent: Sent) => Response) {
  const wire: Sent[] = [];
  server.use(
    http.post("/api/tasks/:id/:action", async ({ request }) => {
      const sent = {
        path: new URL(request.url).pathname,
        key: request.headers.get("Idempotency-Key"),
        body: await request.text(),
      };
      wire.push(sent);
      return answer(sent);
    }),
  );
  return wire;
}

async function states(scope: typeof ravi) {
  return (await readWorkerOutbox(scope)).map((item) => item.state);
}

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(START);
  localStorage.clear();
  clearWorkerOutboxBackoff();
  setAccessToken("tablet-ravi", 7);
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

describe("a write-limit 429 in the middle of a drain", () => {
  it("never resends the delivered duty and sends each waiting duty once after Retry-After", async () => {
    let throttled = true;
    const wire = recordWire((sent) => {
      if (sent.path === "/api/tasks/52/skip" && throttled) return throttle(10, "600");
      return HttpResponse.json({ id: 1, status: "DONE" });
    });
    const delivered = await persistWorkerOperation("/api/tasks/51/complete", undefined, ravi);
    const refused = await persistWorkerOperation(
      "/api/tasks/52/skip",
      '{"reason":"వర్షం వల్ల చేయలేదు"}',
      ravi,
    );
    const behind = await persistWorkerOperation("/api/tasks/53/complete", undefined, ravi);

    await expect(drainWorkerOutbox(ravi, currentRequestScope)).resolves.toEqual({
      replayed: 1,
      rejected: 0,
      remaining: 2,
    });
    expect(wire.map((sent) => sent.path)).toEqual(["/api/tasks/51/complete", "/api/tasks/52/skip"]);
    expect(await states(ravi)).toEqual(["sent", "pending", "pending"]);
    const held = await readWorkerOutbox(ravi);
    for (const item of held.slice(1)) {
      expect(item.reason).toBeUndefined();
      expect(item.status).toBeUndefined();
      expect(item.detail).toBeUndefined();
    }

    // One second short of Retry-After: however often the tablet wakes,
    // nothing goes.
    throttled = false;
    vi.setSystemTime(START + 599_000);
    for (let wake = 0; wake < 4; wake++) await drainWorkerOutbox(ravi, currentRequestScope);
    expect(wire).toHaveLength(2);

    vi.setSystemTime(START + 600_000);
    await expect(drainWorkerOutbox(ravi, currentRequestScope)).resolves.toEqual({
      replayed: 2,
      rejected: 0,
      remaining: 0,
    });
    expect(wire).toEqual([
      { path: "/api/tasks/51/complete", key: delivered.idempotencyKey, body: "" },
      { path: "/api/tasks/52/skip", key: refused.idempotencyKey, body: '{"reason":"వర్షం వల్ల చేయలేదు"}' },
      { path: "/api/tasks/52/skip", key: refused.idempotencyKey, body: '{"reason":"వర్షం వల్ల చేయలేదు"}' },
      { path: "/api/tasks/53/complete", key: behind.idempotencyKey, body: "" },
    ]);
    expect(await states(ravi)).toEqual(["sent", "sent", "sent"]);
    // Every duty went exactly once past the server's limit.
    expect(wire.filter((sent) => sent.path === "/api/tasks/51/complete")).toHaveLength(1);
    expect(wire.filter((sent) => sent.path === "/api/tasks/53/complete")).toHaveLength(1);
  });
});

describe("a write-limit 429 with an unusable wait", () => {
  it.each([
    ["missing", null, 30],
    ["negative", "-5", 30],
    ["an HTTP date", "Sat, 12 Dec 2026 03:10:00 GMT", 30],
    ["zero", "0", 30],
    ["over an hour", "7200", 3600],
  ])("Retry-After %s waits %i seconds, then the same duty goes once", async (_name, header, wait) => {
    let throttled = true;
    const wire = recordWire(() => (throttled ? throttle(60, header) : HttpResponse.json({ id: 1 })));
    const saved = await persistWorkerOperation("/api/tasks/61/complete", undefined, ravi);

    await drainWorkerOutbox(ravi, currentRequestScope);
    expect(wire).toHaveLength(1);
    throttled = false;
    vi.setSystemTime(START + wait * 1000 - 1);
    await drainWorkerOutbox(ravi, currentRequestScope);
    expect(wire).toHaveLength(1);
    expect(await states(ravi)).toEqual(["pending"]);

    vi.setSystemTime(START + wait * 1000);
    await drainWorkerOutbox(ravi, currentRequestScope);
    expect(wire.map((sent) => sent.key)).toEqual([saved.idempotencyKey, saved.idempotencyKey]);
    expect(await states(ravi)).toEqual(["sent"]);
  });
});

describe("the wait belongs to the worker who met the limit", () => {
  it("a handover clears it for the next worker and keeps the first worker's duty saved", async () => {
    const wire = recordWire((sent) =>
      sent.path === "/api/tasks/71/complete" ? throttle(45, "2700") : HttpResponse.json({ id: 2 }),
    );
    const raviDuty = await persistWorkerOperation("/api/tasks/71/complete", undefined, ravi);
    await drainWorkerOutbox(ravi, currentRequestScope);
    expect(wire.map((sent) => sent.path)).toEqual(["/api/tasks/71/complete"]);

    // End of shift (auth-context clears the backoff with the session), and
    // Lakshmi signs in on the same tablet a minute later.
    clearWorkerOutboxBackoff();
    setAccessToken("tablet-lakshmi", 8);
    vi.setSystemTime(START + 60_000);
    const lakshmiDuty = await persistWorkerOperation("/api/tasks/72/complete", undefined, lakshmi);
    await expect(drainWorkerOutbox(lakshmi, currentRequestScope)).resolves.toEqual({
      replayed: 1,
      rejected: 0,
      remaining: 0,
    });
    expect(wire.map((sent) => sent.key)).toEqual([raviDuty.idempotencyKey, lakshmiDuty.idempotencyKey]);
    // Ravi's refused duty is still on the device, pending with its key.
    await expect(readWorkerOutbox(ravi)).resolves.toMatchObject([
      { id: raviDuty.id, state: "pending", idempotencyKey: raviDuty.idempotencyKey },
    ]);
  });
});
