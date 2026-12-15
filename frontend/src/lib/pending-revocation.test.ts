/**
 * security-07: the pending-revocation marker that makes End shift durable
 * across offline periods and reloads.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  PENDING_REVOCATION_STORAGE_KEY,
  beginPendingRevocationAttempt,
  clearPendingRevocation,
  pendingRevocationNoticeVisible,
  readPendingRevocation,
  subscribePendingRevocation,
  writePendingRevocation,
} from "@/lib/pending-revocation";

/** The class the app's localStorage instance actually uses (the test setup
 * may shim it on current Node). */
function localStorageProto(): Storage {
  return Object.getPrototypeOf(window.localStorage) as Storage;
}

afterEach(() => {
  vi.restoreAllMocks();
  clearPendingRevocation();
});

describe("pending revocation marker", () => {
  it("persists the signed-out account under a versioned key and reads it back", () => {
    expect(PENDING_REVOCATION_STORAGE_KEY).toBe("herdly.pendingRevocation.v1");
    expect(readPendingRevocation()).toBeNull();
    const marker = writePendingRevocation(9);
    expect(marker.userId).toBe(9);
    const stored = localStorage.getItem(PENDING_REVOCATION_STORAGE_KEY);
    expect(stored).toBe(marker.raw);
    expect(JSON.parse(stored ?? "{}")).toMatchObject({ userId: 9 });
    expect(readPendingRevocation()).toEqual(marker);
    // Nothing secret is ever stored: no token, only the id and a time.
    expect(stored).not.toMatch(/token|bearer/i);
  });

  it("clears only the marker an attempt read, unless told to clear whatever is pending", () => {
    const first = writePendingRevocation(9);
    const second = writePendingRevocation(9);
    expect(second.raw).not.toBe(first.raw);
    clearPendingRevocation(first);
    expect(readPendingRevocation()?.raw).toBe(second.raw);
    clearPendingRevocation(null);
    expect(readPendingRevocation()?.raw).toBe(second.raw);
    clearPendingRevocation(second);
    expect(readPendingRevocation()).toBeNull();
    writePendingRevocation(3);
    clearPendingRevocation();
    expect(readPendingRevocation()).toBeNull();
    expect(localStorage.getItem(PENDING_REVOCATION_STORAGE_KEY)).toBeNull();
  });

  it("keeps the pending marker when a signed-out tablet signs out again", () => {
    const pending = writePendingRevocation(9);
    expect(writePendingRevocation(null)).toEqual(pending);
    expect(readPendingRevocation()).toEqual(pending);
    clearPendingRevocation();
    expect(writePendingRevocation(null).userId).toBeNull();
  });

  it("treats unreadable stored text as still pending (fail closed)", () => {
    localStorage.setItem(PENDING_REVOCATION_STORAGE_KEY, "not json");
    expect(readPendingRevocation()).toEqual({ userId: null, at: 0, raw: "not json" });
    localStorage.setItem(PENDING_REVOCATION_STORAGE_KEY, "");
    expect(readPendingRevocation()).toBeNull();
  });

  it("falls back to memory when storage refuses the write", () => {
    vi.spyOn(localStorageProto(), "setItem").mockImplementation(() => {
      throw new DOMException("Quota exceeded", "QuotaExceededError");
    });
    const marker = writePendingRevocation(9);
    expect(localStorage.getItem(PENDING_REVOCATION_STORAGE_KEY)).toBeNull();
    expect(readPendingRevocation()).toEqual(marker);
    clearPendingRevocation(marker);
    expect(readPendingRevocation()).toBeNull();
  });

  it("falls back to memory when the storage accessor itself throws", () => {
    const descriptor = Object.getOwnPropertyDescriptor(window, "localStorage");
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      get() {
        throw new DOMException("Blocked", "SecurityError");
      },
    });
    try {
      const marker = writePendingRevocation(9);
      expect(readPendingRevocation()).toEqual(marker);
      clearPendingRevocation();
      expect(readPendingRevocation()).toBeNull();
    } finally {
      if (descriptor) Object.defineProperty(window, "localStorage", descriptor);
    }
  });

  it("empties the key when storage refuses the removal", () => {
    const marker = writePendingRevocation(9);
    vi.spyOn(localStorageProto(), "removeItem").mockImplementation(() => {
      throw new DOMException("Blocked", "SecurityError");
    });
    clearPendingRevocation(marker);
    expect(localStorage.getItem(PENDING_REVOCATION_STORAGE_KEY)).toBe("");
    expect(readPendingRevocation()).toBeNull();
  });
});

describe("pending revocation notice", () => {
  it("shows only while a sign-out is pending and no attempt is on the wire", () => {
    expect(pendingRevocationNoticeVisible()).toBe(false);
    const marker = writePendingRevocation(9);
    expect(pendingRevocationNoticeVisible()).toBe(true);
    const end = beginPendingRevocationAttempt();
    expect(pendingRevocationNoticeVisible()).toBe(false);
    end();
    end();
    expect(pendingRevocationNoticeVisible()).toBe(true);
    clearPendingRevocation(marker);
    expect(pendingRevocationNoticeVisible()).toBe(false);
  });

  it("notifies subscribers of writes, clears, attempts and other tabs", () => {
    const listener = vi.fn();
    const unsubscribe = subscribePendingRevocation(listener);
    const marker = writePendingRevocation(9);
    expect(listener).toHaveBeenCalledTimes(1);
    const end = beginPendingRevocationAttempt();
    end();
    expect(listener).toHaveBeenCalledTimes(3);
    clearPendingRevocation(marker);
    expect(listener).toHaveBeenCalledTimes(4);
    window.dispatchEvent(new StorageEvent("storage", { key: PENDING_REVOCATION_STORAGE_KEY }));
    window.dispatchEvent(new StorageEvent("storage", { key: null }));
    window.dispatchEvent(new StorageEvent("storage", { key: "goatfarm.farmId" }));
    expect(listener).toHaveBeenCalledTimes(6);
    unsubscribe();
    writePendingRevocation(9);
    expect(listener).toHaveBeenCalledTimes(6);
  });

  it("keeps notifying the others when one subscriber throws", () => {
    const broken = subscribePendingRevocation(() => {
      throw new Error("broken");
    });
    const listener = vi.fn();
    const unsubscribe = subscribePendingRevocation(listener);
    writePendingRevocation(9);
    expect(listener).toHaveBeenCalledTimes(1);
    broken();
    unsubscribe();
  });
});
