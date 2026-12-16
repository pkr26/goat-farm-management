/**
 * duties-06: the shed tablet's farm pin moved to lib/tablet-farm.ts, and
 * logoutDestination() sends a pinned tablet's Logout to the PIN pad.
 * worker/layout.test.tsx keeps its read/write cases (now importing this
 * module); these pin the move and the new destination.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  TABLET_FARM_STORAGE_KEY,
  logoutDestination,
  readTabletFarmId,
  writeTabletFarmId,
} from "./tablet-farm";

afterEach(() => {
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("logoutDestination", () => {
  it("is the PIN pad on a tablet pinned to a farm", () => {
    window.localStorage.setItem(TABLET_FARM_STORAGE_KEY, "3");
    expect(logoutDestination()).toBe("/worker/login");
  });

  it.each([[null], ["0"], ["-4"], ["2.5"], ["farm"], [""]])(
    "is the email sign-in page with the pin %s",
    (raw) => {
      if (raw !== null) window.localStorage.setItem(TABLET_FARM_STORAGE_KEY, raw);
      expect(logoutDestination()).toBe("/login");
    },
  );

  it("is the email sign-in page when site data is blocked", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("storage blocked");
    });
    expect(logoutDestination()).toBe("/login");
  });
});

describe("the moved pin helpers", () => {
  it("keeps the key and the setup write", () => {
    expect(TABLET_FARM_STORAGE_KEY).toBe("herdly.tabletFarm");
    expect(writeTabletFarmId(5)).toBe(true);
    expect(readTabletFarmId()).toBe(5);
    expect(writeTabletFarmId(0)).toBe(false);
    expect(readTabletFarmId()).toBe(5);
  });
});
