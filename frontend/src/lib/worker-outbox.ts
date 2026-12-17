/** Transactional, actor/farm scoped device writes. No token or cookie is
 * persisted. Pending and rejected operations never expire or evict each
 * other. An acknowledgement is returned only after IndexedDB commits. */
import { apiFetch, currentRequestScope, type RequestScope } from "@/lib/api-client";
import { randomIdempotencyKey } from "@/lib/idempotent-request";
import { OFFLINE_QUEUE_STORAGE_KEY, isOfflineQueueableMutation, type QueueScopes } from "@/lib/offline-queue";
import { safeStorage } from "@/lib/safe-storage";

export const WORKER_OUTBOX_DB = "herdly-worker-outbox-v2";
export const LEGACY_QUARANTINE_META_PREFIX = "legacy-quarantine:";
const MAX_PENDING = 100;
const MAX_BYTES = 2 * 1024 * 1024;
const REVIEW_AFTER_MS = 72 * 60 * 60 * 1000;
const LEASE_MS = 120_000;
const CHANGE_EVENT = "herdly:worker-outbox";

/** duties-11 (fe-worker-offline-9): what the worker saw when the action was
 * saved, kept on this tablet so its receipt names the duty. It is never sent:
 * the request is the path, the body and the key alone. Done or Skip is not
 * kept here: the receipt reads it from the saved request, the action the
 * server will receive. */
export type WorkerOperationDisplay = {
  /** The duty's title as the tablet showed it, in the language of the save.
   * At most MAX_RECEIPT_TITLE characters. */
  title: string;
  /** The duty's due date, YYYY-MM-DD. */
  dueDate?: string;
  /** The animal's ear tag, for a duty about one animal. */
  animalTag?: string;
};

/** What a caller passes: the board's and the offline page's own fields. */
export type WorkerOperationDisplayInput = {
  title: string;
  dueDate?: string | null;
  animalTag?: string | null;
};

/** Where the action was saved (duties-11): the duty board of a signed-in
 * worker, or the offline page with no server session, whose drafts wait for
 * the original worker's confirmation. It stays with the record through
 * confirmation and delivery, so its receipt can always say it was recorded
 * without sign-in. Records an older build saved have none. */
export type WorkerOperationOrigin = "board" | "offline-draft";

export type WorkerOperation = QueueScopes & {
  id: string;
  path: string;
  method: "POST";
  body: string | null;
  idempotencyKey: string;
  queuedAt: number;
  /** Transaction order, independent of clock skew or equal millisecond stamps. */
  sequence?: number;
  /** Imported IDs need delivery tombstones if their accepted receipts are cleared. */
  legacyImported?: boolean;
  state: "pending" | "review" | "sent";
  reason?: string;
  status?: number;
  /** The server's own words for a 4xx review receipt (frontend-02), kept
   *  for the manager and never toasted: the board shows the localized
   *  sentence with a short code instead. Bounded to MAX_RECEIPT_DETAIL. */
  detail?: string;
  settledAt?: number;
  confirmedAt?: number;
  lastRetriedAt?: number;
  /** duties-11: the duty's label for the receipts, on this tablet only. */
  display?: WorkerOperationDisplay;
  /** duties-11: where it was saved. */
  origin?: WorkerOperationOrigin;
};
export type LegacyQueueQuarantine = {
  raw: string;
  malformedRecords: number;
  quarantinedAt: number;
};
export class OutboxStorageError extends Error {
  constructor() { super("This device could not save the duty. Keep this screen open and try again."); }
}
export class OutboxReviewRequiredError extends Error {
  constructor() { super("This duty already has a saved action needing review."); }
}

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") { reject(new OutboxStorageError()); return; }
    const request = indexedDB.open(WORKER_OUTBOX_DB, 1);
    let rejected = false;
    request.onupgradeneeded = () => {
      request.result.createObjectStore("operations", { keyPath: "id" });
      request.result.createObjectStore("meta", { keyPath: "key" });
    };
    request.onsuccess = () => { if (rejected) request.result.close(); else resolve(request.result); };
    request.onerror = () => reject(new OutboxStorageError());
    request.onblocked = () => { rejected = true; reject(new OutboxStorageError()); };
  });
}

/** All read/modify/write operations use one serializable transaction across
 * tabs. No await is allowed inside the callback: IDB auto-commits idle work. */
async function transaction<T>(
  change: (tx: IDBTransaction, finish: (value: T) => void) => void,
): Promise<T> {
  const db = await openDatabase();
  try {
    return await new Promise<T>((resolve, reject) => {
      let tx: IDBTransaction;
      try { tx = db.transaction(["operations", "meta"], "readwrite", { durability: "strict" }); }
      catch { tx = db.transaction(["operations", "meta"], "readwrite"); }
      let value: T;
      let finished = false;
      tx.oncomplete = () => finished ? resolve(value) : reject(new OutboxStorageError());
      tx.onabort = tx.onerror = () => reject(new OutboxStorageError());
      try { change(tx, (result) => { value = result; finished = true; }); }
      catch { tx.abort(); }
    });
  } finally { db.close(); }
}

function changed(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(CHANGE_EVENT));
}

type LegacySnapshot = {
  raw: string;
  operations: WorkerOperation[];
  malformedRecords: number;
};

function parseLegacyOperation(entry: unknown): WorkerOperation | null {
  if (entry === null || typeof entry !== "object") return null;
  const item = entry as Record<string, unknown>;
  if (item.v !== 1 || typeof item.id !== "string" || !item.id ||
    typeof item.path !== "string" || typeof item.method !== "string" ||
    typeof item.actorScope !== "string" || typeof item.farmScope !== "string" ||
    typeof item.queuedAt !== "number" || !Number.isFinite(item.queuedAt) ||
    (item.body !== null && typeof item.body !== "string") ||
    typeof item.headers !== "object" || item.headers === null) return null;
  const key = Object.entries(item.headers).find(([name]) => name.toLowerCase() === "idempotency-key")?.[1];
  const allowed = isOfflineQueueableMutation(item.path, item.method);
  return {
    id: item.id, path: item.path, method: "POST", body: item.body as string | null,
    actorScope: item.actorScope, farmScope: item.farmScope, queuedAt: item.queuedAt,
    idempotencyKey: typeof key === "string" && key ? key : item.id,
    state: allowed ? "pending" : "review", legacyImported: true,
    ...(!allowed ? { reason: "unsupported" } : {}),
  };
}

function legacySnapshot(): LegacySnapshot | null {
  const storage = safeStorage("local");
  if (storage === null) return null;
  let raw: string | null;
  try { raw = storage.getItem(OFFLINE_QUEUE_STORAGE_KEY); }
  catch { return null; }
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return { raw, operations: [], malformedRecords: 1 };
    const operations: WorkerOperation[] = [];
    let malformedRecords = 0;
    for (const entry of parsed) {
      const operation = parseLegacyOperation(entry);
      if (operation === null) malformedRecords++;
      else operations.push(operation);
    }
    return { raw, operations, malformedRecords };
  } catch { return { raw, operations: [], malformedRecords: 1 }; }
}

function legacyArchiveKey(raw: string): string {
  // A deterministic two-lane checksum prevents repeated migrations from
  // creating unbounded archive copies. The raw value remains the evidence;
  // this checksum is only an IndexedDB key, not an integrity claim.
  let first = 0x811c9dc5;
  let second = 0x9e3779b9;
  for (let index = 0; index < raw.length; index++) {
    const code = raw.charCodeAt(index);
    first = Math.imul(first ^ code, 0x01000193);
    second = Math.imul(second ^ (code + index), 0x85ebca6b);
  }
  return `${LEGACY_QUARANTINE_META_PREFIX}${raw.length}:${(first >>> 0).toString(16)}:${(second >>> 0).toString(16)}`;
}

const deliveredLegacyKey = (id: string) => `delivered-legacy:${id}`;

async function migrateLegacy(): Promise<void> {
  const snapshot = legacySnapshot();
  if (snapshot === null) return;
  const legacy = snapshot.operations;
  await transaction<void>((tx, finish) => {
    const store = tx.objectStore("operations");
    const meta = tx.objectStore("meta");
    const sequenceRequest = meta.get("sequence");
    sequenceRequest.onsuccess = () => {
      let sequence = Number(sequenceRequest.result?.value ?? 0);
      if (!Number.isSafeInteger(sequence) || sequence < 0 || sequence > Number.MAX_SAFE_INTEGER - legacy.length) {
        tx.abort(); return;
      }
      const durableRecords = store.getAll();
      durableRecords.onsuccess = () => {
        const greatestDurableSequence = (durableRecords.result as WorkerOperation[]).reduce(
          (greatest, operation) => typeof operation.sequence === "number" && Number.isSafeInteger(operation.sequence)
            ? Math.max(greatest, operation.sequence) : greatest,
          0,
        );
        for (const operation of legacy) {
          const request = store.get(operation.id);
          request.onsuccess = () => {
            const existing = request.result as WorkerOperation | undefined;
            if (existing !== undefined) {
              // Older imported rows predate this marker. Mark them before a
              // cleanup can remove their only durable acknowledgement.
              if (!existing.legacyImported) store.put({ ...existing, legacyImported: true });
              return;
            }
            const delivered = meta.get(deliveredLegacyKey(operation.id));
            delivered.onsuccess = () => {
              if (delivered.result?.value === true) return;
              // Reject stale metadata before adding any imported ordinal.
              if (greatestDurableSequence >= sequence + 1) { tx.abort(); return; }
              store.add({ ...operation, sequence: ++sequence });
              meta.put({ key: "sequence", value: sequence });
            };
          };
        }
        if (snapshot.malformedRecords > 0) {
          const quarantine: LegacyQueueQuarantine = {
            raw: snapshot.raw,
            malformedRecords: snapshot.malformedRecords,
            quarantinedAt: Date.now(),
          };
          meta.put({ key: legacyArchiveKey(snapshot.raw), value: quarantine });
        }
      };
    };
    finish(undefined);
  });
  // Remove only the exact source that was committed. If another tab changed
  // it, that newer value remains for the next migration. Malformed source is
  // retained byte-for-byte in IndexedDB before this best-effort cleanup.
  try {
    const storage = safeStorage("local");
    if (storage?.getItem(OFFLINE_QUEUE_STORAGE_KEY) === snapshot.raw) {
      storage.removeItem(OFFLINE_QUEUE_STORAGE_KEY);
    }
  } catch {
    // Re-reading the source is harmless and idempotent; never make a healthy
    // IndexedDB outbox unavailable merely because Web Storage is blocked.
  }
}

export async function readWorkerOutbox(scopes: QueueScopes): Promise<WorkerOperation[]> {
  await migrateLegacy();
  return transaction<WorkerOperation[]>((tx, finish) => {
    const request = tx.objectStore("operations").getAll();
    request.onsuccess = () => finish((request.result as WorkerOperation[])
      .filter((item) => item.actorScope === scopes.actorScope && item.farmScope === scopes.farmScope)
      .sort((a, b) => (a.sequence !== undefined && b.sequence !== undefined
        ? a.sequence - b.sequence : a.queuedAt - b.queuedAt) || a.id.localeCompare(b.id)));
  });
}

/** Recoverable, byte-exact legacy sources containing malformed records. */
export async function readLegacyQueueQuarantine(): Promise<LegacyQueueQuarantine[]> {
  await migrateLegacy();
  return transaction<LegacyQueueQuarantine[]>((tx, finish) => {
    const request = tx.objectStore("meta").getAll();
    request.onsuccess = () => finish((request.result as Array<{ key: string; value?: unknown }>)
      .filter((item) => item.key.startsWith(LEGACY_QUARANTINE_META_PREFIX))
      .map((item) => item.value as LegacyQueueQuarantine));
  });
}

/** A receipt's label keeps at most this many characters of the duty's title:
 * enough to name any duty, bounded for the device store (duties-11). */
export const MAX_RECEIPT_TITLE = 500;
/** And of the animal's ear tag. */
export const MAX_RECEIPT_ANIMAL_TAG = 64;
/** A label's text: trimmed, at most `limit` characters (code points, so no
 * character is cut in two), the last an ellipsis when it was longer; null when
 * it is not text or is empty. The receipts check a stored label with it again
 * on every read, since the device store holds whatever any build wrote. */
export function receiptLabelText(value: unknown, limit: number): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (text === "") return null;
  const characters = Array.from(text);
  return characters.length <= limit ? text : `${characters.slice(0, limit - 1).join("")}…`;
}

/** A label's due date: YYYY-MM-DD, as TaskOut.due_date carries it. */
export function isReceiptDueDate(value: unknown): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

/** The label as stored: a title, or no label at all; a well-formed due date
 * and a tag, or neither. */
function receiptDisplay(input: WorkerOperationDisplayInput | undefined): WorkerOperationDisplay | undefined {
  if (input === undefined) return undefined;
  const title = receiptLabelText(input.title, MAX_RECEIPT_TITLE);
  if (title === null) return undefined;
  const animalTag = receiptLabelText(input.animalTag, MAX_RECEIPT_ANIMAL_TAG);
  return {
    title,
    ...(isReceiptDueDate(input.dueDate) ? { dueDate: input.dueDate } : {}),
    ...(animalTag !== null ? { animalTag } : {}),
  };
}

/** duties-02 (x-time-money-units-4, fe-worker-offline-10): the request body
 * of a Done or Skip saved on this tablet. It carries the moment the worker
 * tapped it, or recorded it as an offline draft (`performed_at`), and a
 * Skip's reason. A saved action may reach the server the next morning, or
 * once its worker confirms a draft after signing in again; the server dates
 * the work by this time (within its own bounds: the last 7 days, never
 * before a scheduled duty's due date) instead of the day it arrived, so
 * weaning moves, a doe's re-breed date and a repeating duty's next date are
 * not shifted by the delay. The body is built once, saved with the action,
 * and every retry sends those same bytes under the action's one key. A clock
 * outside the years 1-9999 (which `toISOString` writes as ±YYYYYY, a form
 * the server refuses) sends no time: the server then dates the action when
 * it arrives, as it does any time outside its bounds. */
export function workerActionBody(kind: "complete" | "skip", performedAt: Date, reason = ""): string {
  const year = performedAt.getUTCFullYear();
  const time = Number.isFinite(performedAt.getTime()) && year >= 1 && year <= 9999
    ? { performed_at: performedAt.toISOString() } : {};
  return JSON.stringify(kind === "skip" ? { reason, ...time } : time);
}

export type PersistWorkerOperationOptions = {
  /** The Idempotency-Key of this logical action and all its retries. */
  key?: string;
  /** duties-11: the duty's label for the receipts (never sent). */
  display?: WorkerOperationDisplayInput;
};

type SaveOptions = {
  key: string;
  state: "pending" | "review";
  reason?: string;
  display?: WorkerOperationDisplayInput;
  origin: WorkerOperationOrigin;
};

/** Save a Done or Skip tapped on the duty board by its signed-in worker,
 * before the first request (duties-11: with the duty's label). */
export async function persistWorkerOperation(
  path: string, body: string | undefined, scopes: QueueScopes,
  options: PersistWorkerOperationOptions = {},
): Promise<WorkerOperation> {
  return saveWorkerOperation(path, body, scopes, {
    key: options.key ?? randomIdempotencyKey(),
    state: "pending",
    display: options.display,
    origin: "board",
  });
}

async function saveWorkerOperation(
  path: string, body: string | undefined, scopes: QueueScopes, options: SaveOptions,
): Promise<WorkerOperation> {
  if (!isOfflineQueueableMutation(path, "POST") || !scopes.actorScope || !scopes.farmScope) throw new OutboxStorageError();
  await migrateLegacy();
  // Built from explicit fields (duties-11): whatever else the caller's scopes
  // object carries (the offline page passed its whole saved shift) is not
  // stored with the action.
  const display = receiptDisplay(options.display);
  const operation: WorkerOperation = {
    actorScope: scopes.actorScope, farmScope: scopes.farmScope,
    id: randomIdempotencyKey(), path, method: "POST", body: body ?? null,
    idempotencyKey: options.key, queuedAt: Date.now(), state: options.state, reason: options.reason,
    origin: options.origin,
    ...(display !== undefined ? { display } : {}),
  };
  const accepted = await transaction<WorkerOperation | null>((tx, finish) => {
    const store = tx.objectStore("operations");
    const request = store.getAll();
    request.onsuccess = () => {
      const records = request.result as WorkerOperation[];
      // One unsent action per duty and action (duties-02): matched by the
      // path alone, never the body, which carries the moment of each tap. A
      // second tap, even the next day, gets the saved action back with its
      // own body and key, which is what must be sent; one kept for review
      // refuses the new tap.
      const existing = records.find((item) => item.state !== "sent" && item.actorScope === scopes.actorScope &&
        item.farmScope === scopes.farmScope && item.path === path);
      if (existing) { finish(existing.state === "review" ? null : existing); return; }
      const active = records.filter((item) => item.state !== "sent" &&
        item.actorScope === scopes.actorScope && item.farmScope === scopes.farmScope);
      if (active.length >= MAX_PENDING ||
        new TextEncoder().encode(JSON.stringify([...active, operation])).length > MAX_BYTES) {
        tx.abort(); return;
      }
      const sequenceRequest = tx.objectStore("meta").get("sequence");
      sequenceRequest.onsuccess = () => {
        const sequence = Number(sequenceRequest.result?.value ?? 0) + 1;
        // A lost/decreased counter must never reuse an existing ordinal:
        // readWorkerOutbox orders every durable receipt by this value.
        if (!Number.isSafeInteger(sequence) || sequence <= 0 || records.some((item) =>
          typeof item.sequence === "number" && Number.isSafeInteger(item.sequence) && item.sequence >= sequence)) {
          tx.abort(); return;
        }
        const saved = { ...operation, sequence };
        store.add(saved);
        tx.objectStore("meta").put({ key: "sequence", value: saved.sequence });
        finish(saved);
      };
    };
  });
  if (accepted === null) throw new OutboxReviewRequiredError();
  changed();
  return accepted;
}

/** Save an action entered without a live server session as an untrusted
 * draft. It is never eligible for automatic replay until the original worker
 * signs in to the same farm and explicitly confirms it. duties-11: it keeps
 * the duty's label from the saved shift, so that worker sees what it is. */
export async function persistOfflineWorkerDraft(
  path: string, body: string | undefined, scopes: QueueScopes,
  options: { display?: WorkerOperationDisplayInput } = {},
): Promise<WorkerOperation> {
  return saveWorkerOperation(path, body, scopes, {
    key: randomIdempotencyKey(),
    state: "review",
    reason: "offline-untrusted",
    display: options.display,
    origin: "offline-draft",
  });
}

/** Promote only an offline-origin draft for the currently authenticated
 * actor/farm. Server rejections and stale/conflict receipts are never
 * approvable through this path. */
export async function confirmOfflineWorkerDraft(
  scope: RequestScope, id: string,
): Promise<boolean> {
  assertCleanupScope(scope);
  const confirmed = await transaction<boolean>((tx, finish) => {
    assertCleanupScope(scope);
    const store = tx.objectStore("operations");
    const request = store.get(id);
    request.onsuccess = () => {
      try { assertCleanupScope(scope); }
      catch { tx.abort(); return; }
      const operation = request.result as WorkerOperation | undefined;
      if (operation === undefined || operation.actorScope !== scope.actorScope ||
        operation.farmScope !== scope.farmScope || operation.state !== "review" ||
        operation.reason !== "offline-untrusted") { finish(false); return; }
      store.put({
        ...operation,
        state: "pending",
        reason: undefined,
        status: undefined,
        detail: undefined,
        settledAt: undefined,
        confirmedAt: Date.now(),
      });
      finish(true);
    };
  });
  if (confirmed) changed();
  return confirmed;
}

/** Delete only an unauthenticated offline draft after the original worker
 * signs in to its actor/farm scope and rejects it. Server rejection receipts
 * remain immutable evidence and cannot be removed through this path. */
export async function discardOfflineWorkerDraft(
  scope: RequestScope, id: string,
): Promise<boolean> {
  assertCleanupScope(scope);
  const discarded = await transaction<boolean>((tx, finish) => {
    assertCleanupScope(scope);
    const store = tx.objectStore("operations");
    const request = store.get(id);
    request.onsuccess = () => {
      try { assertCleanupScope(scope); }
      catch { tx.abort(); return; }
      const operation = request.result as WorkerOperation | undefined;
      if (operation === undefined || operation.actorScope !== scope.actorScope ||
        operation.farmScope !== scope.farmScope || operation.state !== "review" ||
        operation.reason !== "offline-untrusted") { finish(false); return; }
      store.delete(id);
      finish(true);
    };
  });
  if (discarded) changed();
  return discarded;
}

/** Resolve a server/staleness review receipt for only the live actor/farm.
 * Retrying preserves its original request and idempotency key. Dismissal is
 * an explicit evidence deletion and is therefore confirmed by the caller. */
export async function resolveWorkerReviewReceipt(
  scope: RequestScope, id: string, resolution: "retry" | "dismiss",
): Promise<boolean> {
  assertCleanupScope(scope);
  const resolved = await transaction<boolean>((tx, finish) => {
    assertCleanupScope(scope);
    const store = tx.objectStore("operations");
    const request = store.get(id);
    request.onsuccess = () => {
      try { assertCleanupScope(scope); }
      catch { tx.abort(); return; }
      const operation = request.result as WorkerOperation | undefined;
      if (operation === undefined || operation.actorScope !== scope.actorScope ||
        operation.farmScope !== scope.farmScope || operation.state !== "review" ||
        operation.reason === "offline-untrusted" ||
        (resolution === "retry" && !isOfflineQueueableMutation(operation.path, operation.method))) {
        finish(false); return;
      }
      if (resolution === "dismiss") store.delete(id);
      else store.put({
        ...operation,
        state: "pending",
        reason: undefined,
        status: undefined,
        detail: undefined,
        settledAt: undefined,
        lastRetriedAt: Date.now(),
      });
      finish(true);
    };
  });
  if (resolved) changed();
  return resolved;
}

/** Retry, from the duty card itself, the review receipt that holds this
 * action (same live actor/farm and path: the same duty, Done or Skip) when
 * `eligible` accepts it, and return it back in "pending" with its original
 * request and idempotency key, or null when there is no such receipt. This
 * is resolveWorkerReviewReceipt's "retry" (the worker's tap is the explicit
 * decision), for a refusal the caller told the worker to answer by tapping
 * the same action again (duties-fu-03: the weighing round refused until its
 * weights are entered). The receipt's saved body is what is retried, not
 * the new tap's (duties-02: each tap's body carries its own moment, and the
 * key was first sent with the saved one). Offline drafts are never matched:
 * they need the original worker's confirmation. Every other receipt keeps
 * refusing a fresh action. */
export async function retryWorkerReviewReceiptFor(
  scope: RequestScope, path: string,
  eligible: (receipt: WorkerOperation) => boolean,
): Promise<WorkerOperation | null> {
  assertCleanupScope(scope);
  const retried = await transaction<WorkerOperation | null>((tx, finish) => {
    assertCleanupScope(scope);
    const store = tx.objectStore("operations");
    const request = store.getAll();
    request.onsuccess = () => {
      try { assertCleanupScope(scope); }
      catch { tx.abort(); return; }
      const receipt = (request.result as WorkerOperation[]).find((item) => item.state === "review" &&
        item.actorScope === scope.actorScope && item.farmScope === scope.farmScope && item.path === path &&
        item.reason !== "offline-untrusted" && isOfflineQueueableMutation(item.path, item.method) && eligible(item));
      if (receipt === undefined) { finish(null); return; }
      const pending: WorkerOperation = {
        ...receipt,
        state: "pending",
        reason: undefined,
        status: undefined,
        detail: undefined,
        settledAt: undefined,
        lastRetriedAt: Date.now(),
      };
      store.put(pending);
      finish(pending);
    };
  });
  if (retried !== null) changed();
  return retried;
}

/** A review receipt keeps at most this many characters of the server's
 *  detail: enough for any refusal sentence, bounded for the device store. */
export const MAX_RECEIPT_DETAIL = 500;

export async function settleWorkerOperation(
  id: string, state: "sent" | "review", reason?: string, status?: number, detail?: string,
): Promise<void> {
  const keptDetail = typeof detail === "string" && detail.length > 0
    ? detail.slice(0, MAX_RECEIPT_DETAIL) : undefined;
  await transaction<void>((tx, finish) => {
    const store = tx.objectStore("operations");
    const request = store.get(id);
    request.onsuccess = () => {
      const operation = request.result as WorkerOperation | undefined;
      // A late rejection cannot overwrite an acknowledgement from another
      // tab. A sent receipt is the strongest evidence of delivery.
      if (operation !== undefined && operation.state !== "sent") store.put({
        ...operation, state, reason, status, detail: keptDetail, settledAt: Date.now(),
      });
      finish(undefined);
    };
  });
  changed();
}

function assertCleanupScope(scope: RequestScope): void {
  const live = currentRequestScope();
  if (live === null || live.actorScope !== scope.actorScope || live.farmScope !== scope.farmScope ||
    live.sessionEpoch !== scope.sessionEpoch || live.farmEpoch !== scope.farmEpoch) {
    throw new DOMException("The worker or farm changed before receipts were cleared.", "AbortError");
  }
}

/** Explicitly remove only this authenticated worker's accepted receipts.
 * Pending/review writes and every other scope are preserved. Imported IDs
 * remain delivered even if an old tab re-imports the original legacy queue. */
export async function clearAcceptedWorkerReceipts(scope: RequestScope, acceptedIds: readonly string[]): Promise<number> {
  assertCleanupScope(scope);
  const confirmedIds = new Set(acceptedIds);
  await migrateLegacy();
  assertCleanupScope(scope);
  const cleared = await transaction<number>((tx, finish) => {
    assertCleanupScope(scope);
    const store = tx.objectStore("operations");
    const request = store.getAll();
    request.onsuccess = () => {
      try { assertCleanupScope(scope); }
      catch { tx.abort(); return; }
      const accepted = (request.result as WorkerOperation[]).filter((operation) =>
        confirmedIds.has(operation.id) && operation.state === "sent" &&
        operation.actorScope === scope.actorScope && operation.farmScope === scope.farmScope);
      for (const operation of accepted) {
        if (operation.legacyImported) {
          tx.objectStore("meta").put({ key: deliveredLegacyKey(operation.id), value: true });
        }
        store.delete(operation.id);
      }
      finish(accepted.length);
    };
  });
  changed();
  return cleared;
}

async function lease(scopes: QueueScopes, owner: string, release = false): Promise<boolean> {
  return transaction<boolean>((tx, finish) => {
    const store = tx.objectStore("meta");
    const key = `drain:${scopes.actorScope}:${scopes.farmScope}`;
    const request = store.get(key);
    request.onsuccess = () => {
      const existing = request.result as { owner: string; expires: number } | undefined;
      if (existing && existing.owner !== owner && existing.expires > Date.now()) { finish(false); return; }
      if (release) store.delete(key);
      else store.put({ key, owner, expires: Date.now() + LEASE_MS });
      finish(true);
    };
  });
}

/** Renew this drain's lease and read one saved duty again, in one
 * transaction, just before it is sent (tab-fu-07's rider on duties-09). The
 * drain sends from the list it read when it started; by the time it reaches
 * a duty, the board may have settled it (a refusal kept for review), the
 * worker may have dismissed it, or another tab may have delivered it. Only a
 * duty that is still pending is sent: a receipt kept for review is never
 * resent automatically. Null: another drain holds the lease. */
async function leaseAndReread(
  scopes: QueueScopes, owner: string, id: string,
): Promise<{ operation: WorkerOperation | undefined } | null> {
  return transaction<{ operation: WorkerOperation | undefined } | null>((tx, finish) => {
    const meta = tx.objectStore("meta");
    const key = `drain:${scopes.actorScope}:${scopes.farmScope}`;
    const request = meta.get(key);
    request.onsuccess = () => {
      const existing = request.result as { owner: string; expires: number } | undefined;
      if (existing && existing.owner !== owner && existing.expires > Date.now()) { finish(null); return; }
      meta.put({ key, owner, expires: Date.now() + LEASE_MS });
      const current = tx.objectStore("operations").get(id);
      current.onsuccess = () => finish({ operation: current.result as WorkerOperation | undefined });
    };
  });
}

export type OutboxDrain = { replayed: number; rejected: number; remaining: number };
const sameScope = (a: QueueScopes | null, b: QueueScopes) => a?.actorScope === b.actorScope && a.farmScope === b.farmScope;
let nextAttempt = 0;
export function clearWorkerOutboxBackoff(): void { nextAttempt = 0; }

/** Device snapshots share the same transactional store, but are never
 * interpreted as server authentication or sent as request credentials. */
export async function writeWorkerSnapshot<T>(key: string, value: T, assertCurrent?: () => void): Promise<void> {
  await transaction<void>((tx, finish) => {
    assertCurrent?.();
    tx.objectStore("meta").put({ key: `snapshot:${key}`, value }); finish(undefined);
  });
}

export async function readWorkerSnapshot<T>(key: string): Promise<T | null> {
  return transaction<T | null>((tx, finish) => {
    const request = tx.objectStore("meta").get(`snapshot:${key}`);
    request.onsuccess = () => finish(request.result?.value ?? null);
  });
}

export async function deleteWorkerSnapshot(key: string): Promise<void> {
  await transaction<void>((tx, finish) => {
    tx.objectStore("meta").delete(`snapshot:${key}`); finish(undefined);
  });
}

export async function drainWorkerOutbox(
  scopes: QueueScopes,
  getScope: () => QueueScopes | null = currentRequestScope,
  send: (operation: WorkerOperation, scope: RequestScope | null) => Promise<unknown> = (operation, scope) => {
    if (scope === null) throw new DOMException("No current worker session.", "AbortError");
    return apiFetch(operation.path, {
      method: operation.method, body: operation.body ?? undefined,
      headers: { "Idempotency-Key": operation.idempotencyKey },
    }, scope);
  },
): Promise<OutboxDrain> {
  const owner = randomIdempotencyKey();
  const boundScope = currentRequestScope();
  let replayed = 0; let rejected = 0;
  const initial = await readWorkerOutbox(scopes);
  if (Date.now() < nextAttempt || !sameScope(getScope(), scopes) || !(await lease(scopes, owner))) {
    return { replayed, rejected, remaining: initial.filter((item) => item.state !== "sent").length };
  }
  try {
    for (const listed of initial) {
      if (listed.state !== "pending") continue;
      if (!sameScope(getScope(), scopes)) break;
      const reread = await leaseAndReread(scopes, owner, listed.id);
      if (reread === null) break;
      // Send only what is still pending now (tab-fu-07): a duty the board
      // settled as needing review, dismissed or delivered meanwhile is left.
      const operation = reread.operation;
      if (operation === undefined || operation.state !== "pending" || !sameScope(operation, scopes)) continue;
      const lastAuthorizedAt = operation.lastRetriedAt ?? operation.confirmedAt ?? operation.queuedAt;
      if (!isOfflineQueueableMutation(operation.path, operation.method) || Date.now() - lastAuthorizedAt >= REVIEW_AFTER_MS) {
        await settleWorkerOperation(operation.id, "review", "stale-or-unsupported"); rejected++; continue;
      }
      try {
        await send(operation, boundScope);
        await settleWorkerOperation(operation.id, "sent"); replayed++;
      } catch (error) {
        const status = (error as { status?: number } | null)?.status;
        if (status === 401 || status === 408 || status === 429) {
          const retry = (error as { retryAfterSeconds?: number }).retryAfterSeconds;
          if (status === 429) {
            // Custom SDK transports can supply malformed hints. Match the
            // bounded delta-seconds policy used by the HTTP error parser.
            const seconds = typeof retry === "number" && Number.isFinite(retry) && retry >= 0
              ? Math.min(retry, 3600) : 30;
            nextAttempt = Date.now() + Math.max(30, seconds) * 1000;
          }
          break;
        }
        if (typeof status === "number" && status >= 400 && status < 500) {
          // Conflict is evidence requiring a decision, never proof that the
          // intended action happened. Keep its original body/key and receipt.
          const detail = (error as { detail?: unknown } | null)?.detail;
          await settleWorkerOperation(
            operation.id, "review", status === 409 ? "conflict" : "rejected", status,
            typeof detail === "string" ? detail : undefined,
          );
          rejected++; continue;
        }
        break;
      }
    }
  } finally { await lease(scopes, owner, true); }
  const records = await readWorkerOutbox(scopes);
  return { replayed, rejected, remaining: records.filter((item) => item.state !== "sent").length };
}

/** What started a run of the shell's outbox worker (duties-09): the shell's
 * mount, the signal returning, the tablet coming back to the front, a saved
 * duty changing on this tablet, or the 30-second poll. */
export type OutboxTrigger = "mount" | "online" | "focus" | "change" | "poll";

/** One finished run: what started it, and its drain's summary, or null when
 * it did not drain (no signal, or replay held back until the password is
 * changed). */
export type OutboxRun = { trigger: OutboxTrigger; drain: OutboxDrain | null };

/** duties-09: the duty board reloads after the outbox, never before it. A
 * run whose drain sent a saved duty, or had one refused, changed what the
 * server holds; the run the returning signal started replaces the board's
 * own reload on reconnect, which used to land before the queued duties were
 * sent and showed them as still to do. An idle poll changes nothing. */
export function shouldRefreshBoardAfter(run: OutboxRun): boolean {
  if (run.trigger === "online") return true;
  return run.drain !== null && run.drain.replayed + run.drain.rejected > 0;
}

export function startWorkerOutbox(
  getScope: () => QueueScopes | null,
  onChange: (records: WorkerOperation[], run: OutboxRun) => void,
  onError: (trigger: OutboxTrigger) => void,
  canReplay: () => boolean = () => true,
): () => void {
  let active = true;
  const run = async (trigger: OutboxTrigger) => {
    const scope = getScope();
    if (scope === null) return;
    try {
      const drain = navigator.onLine && canReplay() ? await drainWorkerOutbox(scope, getScope) : null;
      const records = await readWorkerOutbox(scope);
      if (active && sameScope(getScope(), scope)) onChange(records, { trigger, drain });
    } catch { if (active && sameScope(getScope(), scope)) onError(trigger); }
  };
  const handlers = {
    online: () => { if (active) void run("online"); },
    focus: () => { if (active) void run("focus"); },
    change: () => { if (active) void run("change"); },
  };
  window.addEventListener("online", handlers.online);
  window.addEventListener("focus", handlers.focus);
  window.addEventListener(CHANGE_EVENT, handlers.change);
  // Poll reads committed IDB state from other tabs; local events refresh
  // promptly without storing any identity in a broadcast channel.
  const timer = window.setInterval(() => { if (active) void run("poll"); }, 30_000);
  void run("mount");
  return () => {
    active = false; window.clearInterval(timer);
    window.removeEventListener("online", handlers.online);
    window.removeEventListener("focus", handlers.focus);
    window.removeEventListener(CHANGE_EVENT, handlers.change);
  };
}
