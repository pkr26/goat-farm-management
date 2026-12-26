/**
 * duties-02 independent verification (round 1), the outbox side.
 *
 * A Done or Skip saved on the tablet carries the moment it was tapped or
 * recorded (`performed_at`), and one unsent action is kept per duty and
 * Done/Skip (matched by the path, never the body). These cases aim at what
 * the implementer's own module leaves open:
 *
 * - an offline draft confirmed the next morning is sent with the moment it
 *   was RECORDED, not the moment it was confirmed;
 * - actions an older build saved (no time in the body, or the v1 localStorage
 *   queue) are what a new tap gets back, so they are still sent as saved,
 *   under their own key, and the server dates them on arrival as before;
 * - the weighing round's retry hands back only this duty's own Done receipt:
 *   never its Skip's, another duty's, an offline draft, or a receipt the
 *   caller did not accept.
 */

import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { OFFLINE_QUEUE_STORAGE_KEY } from "@/lib/offline-queue";
import {
  clearWorkerOutboxBackoff,
  confirmOfflineWorkerDraft,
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
/** 18:00 in Nizamabad on 14 Dec 2026, in a shed with no signal. */
const EVENING = new Date("2026-12-14T12:30:00.000Z");
/** 08:10 the next morning, after the worker signs in again. */
const NEXT_MORNING = new Date("2026-12-15T02:40:00.000Z");
/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const WEIGHING_DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
const TE_SKIP_REASON = "టాబ్లెట్‌లో దాటవేశారు";

type Sent = { path: string; body: string | null; key: string };

async function drainAll(): Promise<{ sent: Sent[]; replayed: number }> {
  const sent: Sent[] = [];
  const drained = await drainWorkerOutbox(SCOPES, currentRequestScope, async (operation: WorkerOperation) => {
    sent.push({ path: operation.path, body: operation.body, key: operation.idempotencyKey });
  });
  return { sent, replayed: drained.replayed };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(EVENING);
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  localStorage.clear();
  clearWorkerOutboxBackoff();
  setAccessToken("worker-token", 7);
  setCurrentFarmId("3");
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
  setCurrentFarmId(null);
  setAccessToken(null);
});

describe("an offline draft keeps the moment it was recorded (duties-02)", () => {
  it("confirmed the next morning, it is sent with the evening's time and its own key", async () => {
    const draft = await persistOfflineWorkerDraft(
      "/api/tasks/41/complete", workerActionBody("complete", new Date()), SCOPES,
      { display: { title: "Wean the kids of D-204", dueDate: "2026-12-14" } },
    );
    const skipDraft = await persistOfflineWorkerDraft(
      "/api/tasks/42/skip", workerActionBody("skip", new Date(), TE_SKIP_REASON), SCOPES,
    );

    vi.setSystemTime(NEXT_MORNING);
    const scope = currentRequestScope();
    expect(scope).not.toBeNull();
    expect(await confirmOfflineWorkerDraft(scope!, draft.id)).toBe(true);
    expect(await confirmOfflineWorkerDraft(scope!, skipDraft.id)).toBe(true);
    const { sent, replayed } = await drainAll();

    expect(replayed).toBe(2);
    expect(sent).toEqual([
      {
        path: "/api/tasks/41/complete",
        body: JSON.stringify({ performed_at: EVENING.toISOString() }),
        key: draft.idempotencyKey,
      },
      {
        path: "/api/tasks/42/skip",
        body: JSON.stringify({ reason: TE_SKIP_REASON, performed_at: EVENING.toISOString() }),
        key: skipDraft.idempotencyKey,
      },
    ]);
    // Nothing on the wire carries the confirmation's moment.
    expect(sent.map((item) => item.body).join("")).not.toContain(NEXT_MORNING.toISOString());
  });

  it("an unconfirmed draft is never sent, whatever its moment", async () => {
    await persistOfflineWorkerDraft("/api/tasks/41/complete", workerActionBody("complete", new Date()), SCOPES);

    vi.setSystemTime(NEXT_MORNING);
    const { sent, replayed } = await drainAll();

    expect(replayed).toBe(0);
    expect(sent).toEqual([]);
    expect(await readWorkerOutbox(SCOPES)).toEqual([
      expect.objectContaining({ state: "review", reason: "offline-untrusted" }),
    ]);
  });
});

describe("actions an older build saved are sent as they were saved", () => {
  it("a Done saved with no body is what the next tap gets back: no time is added to it", async () => {
    const legacy = await persistWorkerOperation("/api/tasks/61/complete", undefined, SCOPES, { key: "legacy-done" });

    vi.setSystemTime(NEXT_MORNING);
    const tapped = await persistWorkerOperation(
      "/api/tasks/61/complete", workerActionBody("complete", new Date()), SCOPES, { key: "new-done" },
    );

    expect(tapped).toMatchObject({ id: legacy.id, body: null, idempotencyKey: "legacy-done", state: "pending" });
    const { sent } = await drainAll();
    expect(sent).toEqual([{ path: "/api/tasks/61/complete", body: null, key: "legacy-done" }]);
  });

  it("a Skip saved with only its reason keeps that reason and gets no time", async () => {
    const legacyBody = JSON.stringify({ reason: "Skipped on the tablet" });
    const legacy = await persistWorkerOperation("/api/tasks/62/skip", legacyBody, SCOPES, { key: "legacy-skip" });

    vi.setSystemTime(NEXT_MORNING);
    const tapped = await persistWorkerOperation(
      "/api/tasks/62/skip", workerActionBody("skip", new Date(), TE_SKIP_REASON), SCOPES,
    );

    expect(tapped).toMatchObject({ id: legacy.id, body: legacyBody, idempotencyKey: "legacy-skip" });
    expect(await readWorkerOutbox(SCOPES)).toHaveLength(1);
  });

  it("a Done from the v1 localStorage queue is imported and is what the next tap gets back", async () => {
    localStorage.setItem(OFFLINE_QUEUE_STORAGE_KEY, JSON.stringify([{
      v: 1, id: "v1-done", path: "/api/tasks/63/complete", method: "POST", body: null,
      headers: { "Idempotency-Key": "v1-key" }, queuedAt: EVENING.getTime(), actorScope: "7", farmScope: "3",
    }]));

    vi.setSystemTime(NEXT_MORNING);
    const tapped = await persistWorkerOperation(
      "/api/tasks/63/complete", workerActionBody("complete", new Date()), SCOPES,
    );

    expect(tapped).toMatchObject({ id: "v1-done", body: null, idempotencyKey: "v1-key", legacyImported: true });
    expect(await readWorkerOutbox(SCOPES)).toHaveLength(1);
  });
});

describe("the weighing round's retry takes back only this duty's own Done", () => {
  it("never its Skip receipt, another duty's Done, an offline draft, or a receipt the caller refuses", async () => {
    const skipReceipt = await persistWorkerOperation(
      "/api/tasks/61/skip", workerActionBody("skip", new Date(), "Rain"), SCOPES, { key: "skip-key" },
    );
    await settleWorkerOperation(skipReceipt.id, "review", "conflict", 409, WEIGHING_DETAIL);
    const otherDone = await persistWorkerOperation(
      "/api/tasks/62/complete", workerActionBody("complete", new Date()), SCOPES, { key: "other-key" },
    );
    await settleWorkerOperation(otherDone.id, "review", "conflict", 409, WEIGHING_DETAIL);
    await persistOfflineWorkerDraft("/api/tasks/64/complete", workerActionBody("complete", new Date()), SCOPES);
    vi.setSystemTime(NEXT_MORNING);
    const scope = currentRequestScope()!;

    expect(await retryWorkerReviewReceiptFor(scope, "/api/tasks/61/complete", () => true)).toBeNull();
    expect(await retryWorkerReviewReceiptFor(scope, "/api/tasks/64/complete", () => true)).toBeNull();
    expect(await retryWorkerReviewReceiptFor(scope, "/api/tasks/62/complete", () => false)).toBeNull();
    const retried = await retryWorkerReviewReceiptFor(scope, "/api/tasks/62/complete", () => true);

    expect(retried).toMatchObject({
      id: otherDone.id, state: "pending", idempotencyKey: "other-key",
      body: JSON.stringify({ performed_at: EVENING.toISOString() }),
    });
    const stored = await readWorkerOutbox(SCOPES);
    expect(stored.find((item) => item.id === skipReceipt.id)).toMatchObject({ state: "review" });
    expect(stored.filter((item) => item.state === "pending").map((item) => item.id)).toEqual([otherDone.id]);
  });
});
