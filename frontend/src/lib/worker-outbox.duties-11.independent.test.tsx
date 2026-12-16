/**
 * duties-11 independent tests (fe-worker-offline-9) on the outbox itself, with
 * the real device store (fake-indexeddb): the label saved with each Done or
 * Skip, and where it was saved.
 *
 * Aimed at what the label must never do: be taken from anything but the
 * caller's explicit fields (the offline page used to spread its whole saved
 * shift into each action, and any field of an action carried along that way
 * was stored as if the outbox had written it), take the place of a saved
 * draft's own label or mark, shrink how many actions the tablet can hold, or
 * cut a character in two.
 */

import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { OFFLINE_QUEUE_STORAGE_KEY } from "@/lib/offline-queue";
import { workerReceiptLabel } from "@/lib/worker-receipts";

import {
  clearWorkerOutboxBackoff,
  confirmOfflineWorkerDraft,
  discardOfflineWorkerDraft,
  drainWorkerOutbox,
  MAX_RECEIPT_ANIMAL_TAG,
  MAX_RECEIPT_TITLE,
  OutboxReviewRequiredError,
  OutboxStorageError,
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  type WorkerOperation,
} from "./worker-outbox";

const own = { actorScope: "7", farmScope: "3" };
const TROUGHS = "Scrub the water troughs";
const TICK_SPRAY = "Spray the quarantine shed for ticks";
/** A goat (U+1F410): one character, four bytes in UTF-8, two UTF-16 units. */
const GOAT = "\u{1F410}";
const LONE_SURROGATE = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/;

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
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
  vi.unstubAllGlobals();
});

async function stored(id: string): Promise<WorkerOperation> {
  const record = (await readWorkerOutbox(own)).find((item) => item.id === id);
  expect(record, id).toBeDefined();
  return record!;
}

describe("duties-11 independent: the record is built from the caller's explicit fields", () => {
  it("fields of a saved action carried in the scopes object are never stored: no smuggled label, offline mark, confirmation, state or key", async () => {
    // A scopes object that also carries an action's fields, as a whole saved
    // shift or a copied record would.
    const carried: typeof own = Object.assign({}, own, {
      id: "carried-id", path: "/api/tasks/99/skip", body: '{"reason":"carried"}', idempotencyKey: "carried-key",
      state: "sent", reason: "offline-untrusted", status: 409, detail: "carried detail", settledAt: 1,
      confirmedAt: 2, lastRetriedAt: 3, legacyImported: true, sequence: 4000,
      origin: "offline-draft", display: { title: "Carried title", dueDate: "2020-01-01", animalTag: "X-1" },
    });

    const board = await persistWorkerOperation("/api/tasks/11/complete", undefined, carried, {
      key: "board-key", display: { title: TROUGHS, dueDate: "2026-12-14" },
    });
    const draft = await persistOfflineWorkerDraft("/api/tasks/12/skip", '{"reason":"x"}', carried, {
      display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
    });

    for (const record of [board, await stored(board.id)]) {
      expect(record).toMatchObject({
        ...own, path: "/api/tasks/11/complete", body: null, idempotencyKey: "board-key", state: "pending",
        origin: "board", display: { title: TROUGHS, dueDate: "2026-12-14" },
      });
      expect(record.id).not.toBe("carried-id");
      expect(record.sequence).toBe(1);
      for (const key of ["status", "detail", "settledAt", "confirmedAt", "lastRetriedAt", "legacyImported"] as const) {
        expect(record[key], key).toBeUndefined();
      }
      expect(record.reason).toBeUndefined();
      // Its receipt is a board action's: no offline mark.
      expect(workerReceiptLabel(record)).toMatchObject({ kind: "complete", title: TROUGHS, offlineDraft: false });
    }
    for (const record of [draft, await stored(draft.id)]) {
      expect(record).toMatchObject({
        ...own, path: "/api/tasks/12/skip", state: "review", reason: "offline-untrusted", origin: "offline-draft",
        display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
      });
      expect(record.idempotencyKey).not.toBe("carried-key");
      expect(record.confirmedAt).toBeUndefined();
      expect(record.sequence).toBe(2);
    }
    expect(JSON.stringify(await readWorkerOutbox(own))).not.toMatch(/carried|Carried|X-1/i);
  });

  it("a board action with no label is saved as before, marked as the board's, and names its duty by number", async () => {
    const saved = await persistWorkerOperation("/api/tasks/4821/complete", undefined, own);
    expect(saved).not.toHaveProperty("display");
    expect(saved.origin).toBe("board");
    expect(workerReceiptLabel(saved)).toEqual({
      kind: "complete", taskId: "4821", title: null, dueDate: null, animalTag: null, offlineDraft: false,
    });
  });
});

describe("duties-11 independent: one action per duty keeps its own label and mark", () => {
  it("two tabs saving the same Done with different labels share one record and one label", async () => {
    const [first, second] = await Promise.all([
      persistWorkerOperation("/api/tasks/11/complete", undefined, own, {
        key: "tab-a", display: { title: TROUGHS, dueDate: "2026-12-14" },
      }),
      persistWorkerOperation("/api/tasks/11/complete", undefined, own, {
        key: "tab-b", display: { title: "Another tab's title", dueDate: "2026-12-15", animalTag: "G-12" },
      }),
    ]);
    expect(second.id).toBe(first.id);
    expect(second.idempotencyKey).toBe(first.idempotencyKey);
    expect(second.display).toEqual(first.display);
    const records = await readWorkerOutbox(own);
    expect(records).toHaveLength(1);
    expect(records[0]!.display).toEqual(first.display);
    expect([TROUGHS, "Another tab's title"]).toContain(records[0]!.display?.title);
  });

  it("a board tap on a duty with an unconfirmed offline draft is refused, and the draft keeps its own label and its offline mark", async () => {
    const draft = await persistOfflineWorkerDraft("/api/tasks/12/skip", '{"reason":"x"}', own, {
      display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
    });
    await expect(persistWorkerOperation("/api/tasks/12/skip", '{"reason":"x"}', own, {
      display: { title: "The board's title", dueDate: "2026-12-14", animalTag: "G-12" },
    })).rejects.toBeInstanceOf(OutboxReviewRequiredError);

    const records = await readWorkerOutbox(own);
    expect(records).toHaveLength(1);
    expect(records[0]).toMatchObject({
      id: draft.id, state: "review", reason: "offline-untrusted", origin: "offline-draft",
      display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
    });
    expect(records[0]!.display).not.toHaveProperty("animalTag");
  });

  it("once confirmed, the same Done tapped again returns the draft itself, still marked as recorded without sign-in, with the draft's label", async () => {
    const draft = await persistOfflineWorkerDraft("/api/tasks/13/complete", undefined, own, {
      display: { title: TROUGHS, dueDate: "2026-12-14" },
    });
    expect(await confirmOfflineWorkerDraft(currentRequestScope()!, draft.id)).toBe(true);
    const again = await persistWorkerOperation("/api/tasks/13/complete", undefined, own, {
      key: "board-key", display: { title: "The board's title", dueDate: "2026-12-14" },
    });
    expect(again).toMatchObject({
      id: draft.id, idempotencyKey: draft.idempotencyKey, state: "pending", origin: "offline-draft",
      display: { title: TROUGHS },
    });
    expect(workerReceiptLabel(again).offlineDraft).toBe(true);
  });

  it("a confirmed draft the server refuses keeps its label and its mark, and its receipt asks for review, not confirmation", async () => {
    const draft = await persistOfflineWorkerDraft("/api/tasks/14/skip", '{"reason":"x"}', own, {
      display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
    });
    expect(await confirmOfflineWorkerDraft(currentRequestScope()!, draft.id)).toBe(true);
    const send = vi.fn().mockRejectedValue({ status: 409, detail: "Task is not pending" });
    expect(await drainWorkerOutbox(own, () => own, send)).toMatchObject({ replayed: 0, rejected: 1 });

    const refused = await stored(draft.id);
    expect(refused).toMatchObject({
      state: "review", reason: "conflict", status: 409, origin: "offline-draft",
      display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
    });
    expect(typeof refused.confirmedAt).toBe("number");
    expect(workerReceiptLabel(refused)).toMatchObject({ kind: "skip", title: TICK_SPRAY, offlineDraft: true });
    // A draft already confirmed cannot be confirmed or discarded again.
    expect(await confirmOfflineWorkerDraft(currentRequestScope()!, draft.id)).toBe(false);
    expect(await discardOfflineWorkerDraft(currentRequestScope()!, draft.id)).toBe(false);
  });

  it("discarding a draft removes it with its label from the tablet", async () => {
    const draft = await persistOfflineWorkerDraft("/api/tasks/15/skip", '{"reason":"x"}', own, {
      display: { title: TICK_SPRAY, dueDate: "2026-12-13" },
    });
    expect(await discardOfflineWorkerDraft(currentRequestScope()!, draft.id)).toBe(true);
    expect(await readWorkerOutbox(own)).toEqual([]);
  });
});

describe("duties-11 independent: the label's bounds", () => {
  it("a title of exactly the limit is kept whole; one more character keeps the limit with an ellipsis, and a four-byte character is never cut in two", async () => {
    const exact = GOAT.repeat(MAX_RECEIPT_TITLE);
    const over = GOAT.repeat(MAX_RECEIPT_TITLE + 1);
    const kept = await persistWorkerOperation("/api/tasks/21/complete", undefined, own, { display: { title: exact } });
    const cut = await persistWorkerOperation("/api/tasks/22/complete", undefined, own, { display: { title: over } });

    expect(kept.display?.title).toBe(exact);
    expect(Array.from(cut.display!.title)).toHaveLength(MAX_RECEIPT_TITLE);
    expect(cut.display!.title).toBe(`${GOAT.repeat(MAX_RECEIPT_TITLE - 1)}…`);
    expect(cut.display!.title).not.toMatch(LONE_SURROGATE);
    expect((await stored(cut.id)).display?.title).toBe(cut.display!.title);
  });

  it("an animal tag of exactly the limit is kept whole; a longer one is shortened", async () => {
    const exact = "T".repeat(MAX_RECEIPT_ANIMAL_TAG);
    const kept = await persistWorkerOperation("/api/tasks/23/complete", undefined, own, {
      display: { title: TROUGHS, animalTag: exact },
    });
    const cut = await persistWorkerOperation("/api/tasks/24/complete", undefined, own, {
      display: { title: TROUGHS, animalTag: `${exact}T` },
    });
    expect(kept.display?.animalTag).toBe(exact);
    expect(Array.from(cut.display!.animalTag!)).toHaveLength(MAX_RECEIPT_ANIMAL_TAG);
    expect(cut.display!.animalTag!.endsWith("…")).toBe(true);
  });

  it("only a plain YYYY-MM-DD due date is kept", async () => {
    const cases: Array<[string, boolean]> = [
      ["2026-12-14", true],
      ["2026-12-14T00:00:00Z", false],
      [" 2026-12-14", false],
      ["2026-1-4", false],
      ["14/12/2026", false],
      ["", false],
    ];
    for (const [index, [dueDate, kept]] of cases.entries()) {
      const saved = await persistWorkerOperation(`/api/tasks/${30 + index}/complete`, undefined, own, {
        display: { title: TROUGHS, dueDate },
      });
      if (kept) expect(saved.display?.dueDate, dueDate).toBe(dueDate);
      else expect(saved.display, dueDate).not.toHaveProperty("dueDate");
    }
  });

  it("a full tablet of 100 waiting actions, each with the longest title and tag, is still accepted; the 101st is refused as before", async () => {
    const title = GOAT.repeat(MAX_RECEIPT_TITLE);
    const animalTag = "T".repeat(MAX_RECEIPT_ANIMAL_TAG);
    for (let index = 0; index < 100; index++) {
      await persistWorkerOperation(`/api/tasks/${1000 + index}/complete`, undefined, own, {
        display: { title, dueDate: "2026-12-14", animalTag },
      });
    }
    const records = await readWorkerOutbox(own);
    expect(records).toHaveLength(100);
    expect(records.every((record) => record.display?.title === title)).toBe(true);
    await expect(persistWorkerOperation("/api/tasks/2000/complete", undefined, own, {
      display: { title, dueDate: "2026-12-14", animalTag },
    })).rejects.toBeInstanceOf(OutboxStorageError);
    await expect(persistOfflineWorkerDraft("/api/tasks/2001/complete", undefined, own, {
      display: { title: TROUGHS },
    })).rejects.toBeInstanceOf(OutboxStorageError);
  }, 30_000);
});

describe("duties-11 independent: actions an older build queued", () => {
  it("an action imported from the old browser queue has no label and no mark, and its receipt names the duty by number", async () => {
    localStorage.setItem(OFFLINE_QUEUE_STORAGE_KEY, JSON.stringify([{
      v: 1, id: "legacy-1", path: "/api/tasks/4821/skip", method: "POST", body: '{"reason":"old"}',
      actorScope: "7", farmScope: "3", queuedAt: Date.UTC(2026, 11, 1), headers: { "Idempotency-Key": "legacy-key" },
    }]));
    const [imported] = await readWorkerOutbox(own);
    expect(imported).toMatchObject({ id: "legacy-1", idempotencyKey: "legacy-key", state: "pending", legacyImported: true });
    expect(imported).not.toHaveProperty("display");
    expect(imported).not.toHaveProperty("origin");
    expect(workerReceiptLabel(imported!)).toEqual({
      kind: "skip", taskId: "4821", title: null, dueDate: null, animalTag: null, offlineDraft: false,
    });
  });
});
