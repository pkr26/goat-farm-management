/**
 * A sign-out the server has not heard yet (security-07, fe-worker-offline-1).
 *
 * The refresh cookie is httpOnly: only a server answer to POST
 * /api/auth/logout can revoke and delete it. A worker who taps End shift
 * with no signal is signed out locally, but the cookie survives, and before
 * this marker the next online launch refreshed it and silently signed that
 * worker back in on the shared tablet.
 *
 * signOut writes this marker BEFORE it sends the logout, and only a
 * definitive server answer clears it. While it exists the app never
 * refreshes (lib/api-client.ts refuses), the AuthProvider finishes the
 * revocation with a bearer-less, cookie-only logout at launch, on 'online'
 * and when the tablet becomes visible, and every sign-in form tries once
 * more before posting credentials. A normal sign-in clears it, because its
 * Set-Cookie replaced the old cookie: the API client clears it inside the
 * cookie lock the moment that sign-in's answer arrives, so no revocation
 * queued behind it, or fired before the form reaches signIn(), can present
 * the NEW cookie (signIn() clears it again as a backstop). The cookie-free
 * tablet setup and a login answered with a TOTP challenge keep it.
 *
 * Every storage access is guarded. When the marker cannot be persisted it is
 * kept in this realm's memory instead, so at least this page lifetime still
 * never refreshes the cookie it could not revoke.
 *
 * This module imports nothing from the app beyond safe-storage, so the API
 * client can read it without an import cycle.
 */

import { safeStorage } from "@/lib/safe-storage";

export const PENDING_REVOCATION_STORAGE_KEY = "herdly.pendingRevocation.v1";

export interface PendingRevocation {
  /** The account that signed out, for diagnostics only: the cookie itself
   *  is httpOnly and cannot be inspected. */
  readonly userId: number | null;
  /** When the sign-out was asked for (epoch milliseconds). */
  readonly at: number;
  /** The stored text. A definitive answer clears the marker only while the
   *  stored text is still the one its own attempt read. */
  readonly raw: string;
}

let memoryMarker: PendingRevocation | null = null;
let attemptsInFlight = 0;
const listeners = new Set<() => void>();

function notify(): void {
  for (const listener of [...listeners]) {
    try {
      listener();
    } catch {
      /* one broken subscriber must not stop the others */
    }
  }
}

function parse(raw: string): PendingRevocation {
  try {
    const value = JSON.parse(raw) as { userId?: unknown; at?: unknown };
    const userId =
      typeof value.userId === "number" && Number.isSafeInteger(value.userId) && value.userId > 0
        ? value.userId
        : null;
    const at = typeof value.at === "number" && Number.isFinite(value.at) ? value.at : 0;
    return { userId, at, raw };
  } catch {
    // Unreadable text is still a pending sign-out: fail closed.
    return { userId: null, at: 0, raw };
  }
}

function readStored(): string | null {
  try {
    const raw = safeStorage("local")?.getItem(PENDING_REVOCATION_STORAGE_KEY) ?? null;
    // An emptied key is the fallback "cleared" state (see clear below).
    return raw === null || raw === "" ? null : raw;
  } catch {
    return null;
  }
}

function nonce(): string {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
  } catch {
    /* fall through */
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

/** The pending sign-out, or null when every sign-out reached the server. */
export function readPendingRevocation(): PendingRevocation | null {
  const raw = readStored();
  if (raw !== null) return parse(raw);
  return memoryMarker;
}

/** Record that a sign-out is about to be sent and must not be forgotten if
 *  it fails. A sign-out while already signed out (no user) keeps the marker
 *  that is still pending instead of replacing it. */
export function writePendingRevocation(userId: number | null): PendingRevocation {
  if (userId === null) {
    const existing = readPendingRevocation();
    if (existing !== null) return existing;
  }
  const raw = JSON.stringify({ userId, at: Date.now(), id: nonce() });
  const marker = parse(raw);
  let persisted = false;
  try {
    const storage = safeStorage("local");
    if (storage !== null) {
      storage.setItem(PENDING_REVOCATION_STORAGE_KEY, raw);
      persisted = storage.getItem(PENDING_REVOCATION_STORAGE_KEY) === raw;
    }
  } catch {
    persisted = false;
  }
  memoryMarker = persisted ? null : marker;
  notify();
  return marker;
}

/** Clear the marker. With `expected`, only while the stored marker is still
 *  that one: a newer sign-out's marker belongs to its own attempt. Without
 *  it, unconditionally (a sign-in replaced the cookie). */
export function clearPendingRevocation(expected?: PendingRevocation | null): void {
  if (expected !== undefined) {
    if (expected === null) return;
    const current = readPendingRevocation();
    if (current === null || current.raw !== expected.raw) return;
  }
  memoryMarker = null;
  try {
    const storage = safeStorage("local");
    if (storage !== null && storage.getItem(PENDING_REVOCATION_STORAGE_KEY) !== null) {
      try {
        storage.removeItem(PENDING_REVOCATION_STORAGE_KEY);
      } catch {
        // Some wrappers allow writes while removal is blocked.
        storage.setItem(PENDING_REVOCATION_STORAGE_KEY, "");
      }
    }
  } catch {
    /* blocked storage: nothing was persisted there to clear */
  }
  notify();
}

/** Mark one revocation request as on the wire. The returned function ends
 *  it (calling it again is harmless). */
export function beginPendingRevocationAttempt(): () => void {
  attemptsInFlight += 1;
  notify();
  let ended = false;
  return () => {
    if (ended) return;
    ended = true;
    attemptsInFlight = Math.max(0, attemptsInFlight - 1);
    notify();
  };
}

/** True while a sign-out is still pending and no attempt to finish it is on
 *  the wire: the worker shell then says it will finish once back online.
 *  A sign-out the server answers at once never shows the notice. */
export function pendingRevocationNoticeVisible(): boolean {
  return attemptsInFlight === 0 && readPendingRevocation() !== null;
}

/** Listen for marker and attempt changes, in this tab and (through the
 *  storage event) in other tabs. */
export function subscribePendingRevocation(listener: () => void): () => void {
  listeners.add(listener);
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key === PENDING_REVOCATION_STORAGE_KEY) listener();
  };
  const target = typeof window !== "undefined" ? window : null;
  target?.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    target?.removeEventListener("storage", onStorage);
  };
}
