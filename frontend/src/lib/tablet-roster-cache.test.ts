/**
 * security-02 (UI-047): the shared tablet keeps the last good name list of
 * its pinned farm, so a throttled or unreachable roster still shows names.
 * Only names this tablet already displayed are kept, per farm and page; a
 * corrupt or foreign entry reads as nothing, and a blocked store never throws.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  TABLET_ROSTER_STORAGE_KEY,
  clearSavedRoster,
  readSavedRosterPage,
  saveRosterPage,
} from "./tablet-roster-cache";

const PAGE = {
  items: [
    { membership_id: 21, display_name: "Lakshmi" },
    { membership_id: 22, display_name: "Ravi" },
  ],
  next_after_membership_id: 22,
};

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("the tablet's saved roster", () => {
  it("returns the page it saved, for that farm and cursor only", () => {
    saveRosterPage(3, 0, PAGE);
    saveRosterPage(3, 22, { items: [{ membership_id: 23, display_name: "Sita" }], next_after_membership_id: null });
    expect(readSavedRosterPage(3, 0)).toEqual(PAGE);
    expect(readSavedRosterPage(3, 22)?.items.map((entry) => entry.display_name)).toEqual(["Sita"]);
    expect(readSavedRosterPage(3, 99)).toBeNull();
    expect(readSavedRosterPage(4, 0)).toBeNull();
  });

  it("keeps one farm: saving another farm's page drops the first farm's names", () => {
    saveRosterPage(3, 0, PAGE);
    saveRosterPage(4, 0, { items: [{ membership_id: 31, display_name: "Hill" }], next_after_membership_id: null });
    expect(readSavedRosterPage(3, 0)).toBeNull();
    expect(readSavedRosterPage(4, 0)?.items).toHaveLength(1);
  });

  it("treats an empty saved page as no saved names", () => {
    saveRosterPage(3, 0, PAGE);
    saveRosterPage(3, 0, { items: [], next_after_membership_id: null });
    expect(readSavedRosterPage(3, 0)).toBeNull();
  });

  it.each([
    "not json",
    JSON.stringify({ v: 2, farmId: 3, pages: {} }),
    JSON.stringify({ v: 1, farmId: "3", pages: { "0": PAGE } }),
    JSON.stringify({ v: 1, farmId: 3, pages: { "0": { items: [{ membership_id: -1, display_name: "x" }], next_after_membership_id: null } } }),
    JSON.stringify({ v: 1, farmId: 3, pages: { "0": { items: [{ membership_id: 1, display_name: 5 }], next_after_membership_id: null } } }),
    JSON.stringify({ v: 1, farmId: 3, pages: { "0": { items: "Lakshmi", next_after_membership_id: null } } }),
    JSON.stringify({ v: 1, farmId: 3, pages: { "0": { items: PAGE.items, next_after_membership_id: "22" } } }),
  ])("reads a malformed entry as nothing: %s", (raw) => {
    localStorage.setItem(TABLET_ROSTER_STORAGE_KEY, raw);
    expect(readSavedRosterPage(3, 0)).toBeNull();
  });

  it("caps a page at the roster's 100 names", () => {
    const items = Array.from({ length: 101 }, (_, index) => ({
      membership_id: index + 1,
      display_name: `Worker ${index + 1}`,
    }));
    localStorage.setItem(
      TABLET_ROSTER_STORAGE_KEY,
      JSON.stringify({ v: 1, farmId: 3, pages: { "0": { items, next_after_membership_id: null } } }),
    );
    expect(readSavedRosterPage(3, 0)).toBeNull();
  });

  it("forgets everything on clear", () => {
    saveRosterPage(3, 0, PAGE);
    clearSavedRoster();
    expect(localStorage.getItem(TABLET_ROSTER_STORAGE_KEY)).toBeNull();
    expect(readSavedRosterPage(3, 0)).toBeNull();
  });

  it("never throws when the store is full or blocked", () => {
    const refusing = {
      getItem: () => {
        throw new DOMException("blocked", "SecurityError");
      },
      setItem: () => {
        throw new DOMException("quota", "QuotaExceededError");
      },
      removeItem: () => {
        throw new DOMException("blocked", "SecurityError");
      },
    } as unknown as Storage;
    vi.spyOn(window, "localStorage", "get").mockReturnValue(refusing);
    expect(() => saveRosterPage(3, 0, PAGE)).not.toThrow();
    expect(readSavedRosterPage(3, 0)).toBeNull();
    expect(() => clearSavedRoster()).not.toThrow();
  });

  it("never throws when site data is off altogether", () => {
    vi.spyOn(window, "localStorage", "get").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    expect(() => saveRosterPage(3, 0, PAGE)).not.toThrow();
    expect(readSavedRosterPage(3, 0)).toBeNull();
    expect(() => clearSavedRoster()).not.toThrow();
  });
});
