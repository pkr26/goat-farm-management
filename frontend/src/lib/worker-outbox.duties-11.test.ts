/**
 * duties-11 (fe-worker-offline-9): each saved Done or Skip keeps a device-only
 * label (the duty's title as the tablet showed it, its due date, and the
 * animal's tag for a duty about one animal) and where it was saved: the live
 * duty board, or the offline page without a server session.
 *
 * Before this the record held only the request (path, body, key) and its
 * scope, so the receipts could only say 'Duty 4821'. The label is for the
 * tablet's receipts alone: the request the server receives is unchanged. The
 * record is built from explicit fields, so whatever else a caller's scopes
 * object carries (the offline page passed its whole saved shift) is not
 * stored with the action.
 */

import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { server } from "@/test/msw-server";

import {
  clearWorkerOutboxBackoff,
  confirmOfflineWorkerDraft,
  drainWorkerOutbox,
  MAX_RECEIPT_TITLE,
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  resolveWorkerReviewReceipt,
  retryWorkerReviewReceiptFor,
  settleWorkerOperation,
  WORKER_OUTBOX_DB,
  type WorkerOperation,
} from "./worker-outbox";

const own = { actorScope: "7", farmScope: "3" };
const TITLE = "Wean kid K-17 into the kid pen";
const TELUGU_TITLE = "పిల్ల K-17 కి పాలు మాన్పించి పిల్లల దొడ్డిలోకి మార్చండి";

/** Every field a saved action may hold (WorkerOperation's own keys). */
const OPERATION_KEYS = new Set([
  "actorScope", "farmScope", "id", "path", "method", "body", "idempotencyKey", "queuedAt",
  "sequence", "legacyImported", "state", "reason", "status", "detail", "settledAt",
  "confirmedAt", "lastRetriedAt", "display", "origin",
]);

/** Each request that reached the server: where, its key, its body and headers. */
let wire: Array<{ path: string; key: string | null; body: string; headers: string }>;

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  localStorage.clear();
  clearWorkerOutboxBackoff();
  setAccessToken("tablet-worker", 7);
  setCurrentFarmId("3");
  wire = [];
  server.use(
    http.post("/api/tasks/:id/:action", async ({ request }) => {
      wire.push({
        path: new URL(request.url).pathname,
        key: request.headers.get("Idempotency-Key"),
        body: await request.text(),
        headers: JSON.stringify([...request.headers.entries()]),
      });
      return HttpResponse.json({ id: 1, status: "DONE" });
    }),
  );
});

afterEach(() => {
  clearWorkerOutboxBackoff();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.clear();
  vi.unstubAllGlobals();
});

/** The stored record, read back from the device. */
async function stored(id: string): Promise<WorkerOperation> {
  const record = (await readWorkerOutbox(own)).find((item) => item.id === id);
  expect(record, id).toBeDefined();
  return record!;
}

/** Put records straight into the device store, as an older build left them. */
async function seed(records: WorkerOperation[]): Promise<void> {
  await readWorkerOutbox(own);
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(WORKER_OUTBOX_DB, 1);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(["operations", "meta"], "readwrite");
      for (const record of records) tx.objectStore("operations").put(record);
      tx.objectStore("meta").put({
        key: "sequence", value: Math.max(0, ...records.map((record) => record.sequence ?? 0)),
      });
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error);
    });
  } finally { db.close(); }
}

describe("duties-11: the label saved with a Done or Skip", () => {
  it("keeps the duty's title, due date and animal tag with a board action, marked as saved on the board", async () => {
    const saved = await persistWorkerOperation("/api/tasks/12/complete", undefined, own, {
      key: "board-key",
      display: { title: TITLE, dueDate: "2026-12-01", animalTag: "K-17" },
    });
    expect(saved).toMatchObject({
      idempotencyKey: "board-key", state: "pending", origin: "board",
      display: { title: TITLE, dueDate: "2026-12-01", animalTag: "K-17" },
    });
    expect(await stored(saved.id)).toMatchObject({
      idempotencyKey: "board-key", origin: "board",
      display: { title: TITLE, dueDate: "2026-12-01", animalTag: "K-17" },
    });
  });

  it("keeps the label of an offline draft, marked as recorded offline, through confirmation and delivery", async () => {
    const draft = await persistOfflineWorkerDraft("/api/tasks/12/skip", '{"reason":"x"}', own, {
      display: { title: TELUGU_TITLE, dueDate: "2026-12-01" },
    });
    expect(draft).toMatchObject({
      state: "review", reason: "offline-untrusted", origin: "offline-draft",
      display: { title: TELUGU_TITLE, dueDate: "2026-12-01" },
    });
    expect(draft.display).not.toHaveProperty("animalTag");

    expect(await confirmOfflineWorkerDraft(currentRequestScope()!, draft.id)).toBe(true);
    const confirmed = await stored(draft.id);
    expect(confirmed).toMatchObject({
      state: "pending", origin: "offline-draft", display: { title: TELUGU_TITLE, dueDate: "2026-12-01" },
    });
    expect(confirmed.reason).toBeUndefined();

    await drainWorkerOutbox(own, currentRequestScope);
    expect(await stored(draft.id)).toMatchObject({
      state: "sent", origin: "offline-draft", display: { title: TELUGU_TITLE },
    });
  });

  it("never sends the label: the request is the path, the body and the key, as before", async () => {
    const done = await persistWorkerOperation("/api/tasks/12/complete", undefined, own, {
      key: "done-key", display: { title: TITLE, dueDate: "2026-12-01", animalTag: "K-17" },
    });
    const skip = await persistWorkerOperation("/api/tasks/13/skip", '{"reason":"Skipped on the tablet"}', own, {
      key: "skip-key", display: { title: TELUGU_TITLE, dueDate: "2026-12-02" },
    });
    expect(await drainWorkerOutbox(own, currentRequestScope)).toMatchObject({ replayed: 2, rejected: 0 });

    expect(wire.map(({ path, key, body }) => ({ path, key, body }))).toEqual([
      { path: "/api/tasks/12/complete", key: "done-key", body: "" },
      { path: "/api/tasks/13/skip", key: "skip-key", body: '{"reason":"Skipped on the tablet"}' },
    ]);
    for (const request of wire) {
      for (const text of [TITLE, TELUGU_TITLE, "K-17", "2026-12-01", "2026-12-02", "offline-draft", "board"]) {
        expect(request.body, text).not.toContain(text);
        expect(request.headers, text).not.toContain(text);
      }
    }
    expect((await stored(done.id)).display?.title).toBe(TITLE);
    expect((await stored(skip.id)).display?.title).toBe(TELUGU_TITLE);
  });

  it("stores only the action's own fields, whatever else the caller's scopes object carries", async () => {
    // The offline page used to pass its whole saved shift as the scopes.
    const shift = {
      ...own, version: 1, workerName: "Lakshmi", farmName: "East Farm", verifiedAt: 1, expiresAt: 2,
      tasks: [{ id: 12, title: TITLE, dueDate: "2026-12-01", canComplete: true, canSkip: true }],
    };
    const draft = await persistOfflineWorkerDraft("/api/tasks/12/complete", undefined, shift, {
      display: { title: TITLE, dueDate: "2026-12-01" },
    });
    const board = await persistWorkerOperation("/api/tasks/13/complete", undefined, shift);
    for (const record of [draft, board, await stored(draft.id), await stored(board.id)]) {
      expect(Object.keys(record).filter((key) => !OPERATION_KEYS.has(key))).toEqual([]);
      expect(record).toMatchObject(own);
    }
    expect(JSON.stringify(await readWorkerOutbox(own))).not.toContain("East Farm");
  });

  it("bounds the label: a long title is shortened, a malformed date or an empty tag is left out, an empty title keeps no label", async () => {
    const long = "ఆ".repeat(MAX_RECEIPT_TITLE + 50);
    const first = await persistWorkerOperation("/api/tasks/21/complete", undefined, own, {
      display: { title: `  ${long}  `, dueDate: "1 Dec 2026", animalTag: "   " },
    });
    expect(Array.from(first.display!.title)).toHaveLength(MAX_RECEIPT_TITLE);
    expect(first.display!.title.endsWith("…")).toBe(true);
    expect(first.display).not.toHaveProperty("dueDate");
    expect(first.display).not.toHaveProperty("animalTag");

    const second = await persistWorkerOperation("/api/tasks/22/complete", undefined, own, {
      display: { title: "   ", dueDate: "2026-12-01", animalTag: "K-17" },
    });
    expect(second).not.toHaveProperty("display");
    expect(second.origin).toBe("board");

    const third = await persistWorkerOperation("/api/tasks/23/complete", undefined, own, {
      display: { title: TITLE, dueDate: null, animalTag: null },
    });
    expect(third.display).toEqual({ title: TITLE });
  });

  it("keeps the label through a refusal, a retry and the weighing round's retry from the card", async () => {
    const saved = await persistWorkerOperation("/api/tasks/31/complete", undefined, own, {
      key: "round-key", display: { title: TITLE, dueDate: "2026-12-01" },
    });
    await settleWorkerOperation(saved.id, "review", "conflict", 409, "Record the weights first");
    expect(await stored(saved.id)).toMatchObject({ state: "review", origin: "board", display: { title: TITLE } });

    const retried = await retryWorkerReviewReceiptFor(
      currentRequestScope()!, "/api/tasks/31/complete", undefined, () => true,
    );
    expect(retried).toMatchObject({ state: "pending", origin: "board", display: { title: TITLE } });
    await settleWorkerOperation(saved.id, "review", "rejected", 422);
    expect(await resolveWorkerReviewReceipt(currentRequestScope()!, saved.id, "retry")).toBe(true);
    expect(await stored(saved.id)).toMatchObject({
      state: "pending", idempotencyKey: "round-key", origin: "board", display: { title: TITLE, dueDate: "2026-12-01" },
    });
  });

  it("a second tap on the same duty returns the saved action with its own label", async () => {
    const first = await persistWorkerOperation("/api/tasks/41/complete", undefined, own, {
      key: "first-key", display: { title: TITLE, dueDate: "2026-12-01" },
    });
    const again = await persistWorkerOperation("/api/tasks/41/complete", undefined, own, {
      key: "second-key", display: { title: "Another title", dueDate: "2026-12-09" },
    });
    expect(again.id).toBe(first.id);
    expect(again).toMatchObject({ idempotencyKey: "first-key", display: { title: TITLE, dueDate: "2026-12-01" } });
    expect(await readWorkerOutbox(own)).toHaveLength(1);
  });

  it("still drains a record an older build saved, with no label and no origin", async () => {
    await seed([{
      ...own, id: "legacy-1", path: "/api/tasks/51/complete", method: "POST", body: null,
      idempotencyKey: "legacy-key", queuedAt: Date.now(), sequence: 1, state: "pending",
    }]);
    expect(await drainWorkerOutbox(own, currentRequestScope)).toMatchObject({ replayed: 1, rejected: 0 });
    expect(wire.map(({ path, key }) => ({ path, key }))).toEqual([{ path: "/api/tasks/51/complete", key: "legacy-key" }]);
    const legacy = await stored("legacy-1");
    expect(legacy.state).toBe("sent");
    expect(legacy).not.toHaveProperty("display");
    expect(legacy).not.toHaveProperty("origin");
  });
});
