/**
 * The re-count frame of the user's own festival list (planning-01).
 *
 * The editor re-counts the user's own list from the list as it stood before a
 * run of start-month moves, so a month a move dropped (it fell before the
 * plan) comes back when the start moves back. The frame must survive a move
 * that dropped every month (the list is [] in between), must not survive an
 * edit that changed the list some other way, and must never apply to the
 * embedded calendar's list or to a document older than the anchor key.
 *
 * Month arithmetic (month 1 = the start month): from 2026-08 May 2027 is 10
 * and May 2028 22; from 2027-06 May 2028 is 12; from 2028-08 both are gone.
 */

import { describe, expect, it } from "vitest";

import type { SalesAssumptions } from "@/api/generated/models";

import { festivalFrameFor, shiftFestivalMonths, type FestivalFrame } from "./festival-months";

function own(months: number[] | null): SalesAssumptions {
  return { festival_sale_months: months, festival_months_anchor: null };
}

const MAY_2027_AND_2028: FestivalFrame = { start: "2026-08", months: [10, 22] };

describe("festivalFrameFor", () => {
  it("starts a frame from the user's own list and its start month", () => {
    expect(festivalFrameFor(null, own([10, 22]), "2026-08")).toEqual(MAY_2027_AND_2028);
    // An explicit "no festival months" stays empty wherever the start moves.
    const empty = festivalFrameFor(null, own([]), "2026-08");
    expect(empty).toEqual({ start: "2026-08", months: [] });
    expect(shiftFestivalMonths(empty!.months, empty!.start, "2026-03")).toEqual([]);
  });

  it("keeps the remembered frame while the list is what it gives for the start", () => {
    // 2027-06: May 2027 fell before the plan, May 2028 is month 12.
    expect(festivalFrameFor(MAY_2027_AND_2028, own([12]), "2027-06")).toBe(MAY_2027_AND_2028);
    // 2028-08: both fell before the plan and the list is [], yet the frame
    // still holds them, so moving back restores them.
    expect(festivalFrameFor(MAY_2027_AND_2028, own([]), "2028-08")).toBe(MAY_2027_AND_2028);
    expect(shiftFestivalMonths(MAY_2027_AND_2028.months, "2026-08", "2028-05")).toEqual([1]);
    // A half-typed start month cannot be checked: the frame is kept as is.
    expect(festivalFrameFor(MAY_2027_AND_2028, own([12]), "2027-")).toBe(MAY_2027_AND_2028);
  });

  it("starts afresh when the list no longer matches the remembered frame", () => {
    // The list was changed by something other than a start move.
    expect(festivalFrameFor(MAY_2027_AND_2028, own([3]), "2027-06")).toEqual({
      start: "2027-06",
      months: [3],
    });
    expect(festivalFrameFor(MAY_2027_AND_2028, own([12, 15]), "2027-06")).toEqual({
      start: "2027-06",
      months: [12, 15],
    });
  });

  it("never re-counts the embedded calendar's list or a document older than the key", () => {
    const anchored: SalesAssumptions = {
      festival_sale_months: [10, 22],
      festival_months_anchor: "2026-08",
    };
    expect(festivalFrameFor(MAY_2027_AND_2028, anchored, "2026-08")).toBeNull();
    expect(festivalFrameFor(null, { festival_sale_months: [10, 22] }, "2026-08")).toBeNull();
    // Not worked out yet (Reset, or the calendar has no month in the plan).
    expect(festivalFrameFor(MAY_2027_AND_2028, own(null), "2026-08")).toBeNull();
    expect(festivalFrameFor(null, undefined, "2026-08")).toBeNull();
  });

  it("needs a real start month to count a new frame from", () => {
    expect(festivalFrameFor(null, own([10]), "")).toBeNull();
    expect(festivalFrameFor(null, own([10]), undefined)).toBeNull();
    expect(festivalFrameFor(null, own([10]), "2026-13")).toBeNull();
  });
});
