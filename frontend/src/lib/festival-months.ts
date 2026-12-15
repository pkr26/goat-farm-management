/**
 * Bakrid festival months in the simulation documents (planning-01).
 *
 * `sales.festival_sale_months` counts months from `meta.start_year_month`
 * (month 1 = the start month), so a list worked out for one start month names
 * the wrong calendar months under another. The server records where a list
 * came from in `sales.festival_months_anchor`:
 *
 * - a "YYYY-MM": the embedded Bakrid calendar, worked out for that start
 *   month. The server works it out again for the document's own start month
 *   and horizon on every run and save, so the editor never edits or shifts it,
 *   and names (and Customize copies) the months the run prices from the same
 *   calendar (bakrid-calendar.ts), never from the list it holds;
 * - null: the user's own list. Its numbers belong to the start month, so a
 *   start-month move shifts them to stay on the same calendar months
 *   (festivalFrameFor);
 * - absent (a document older than the key): the server infers where the list
 *   came from, so the editor sends it untouched.
 *
 * Confirmed festival dates (`festival_date_overrides`) replace the list,
 * wherever it came from: the server works the months out from the dates and
 * saves that list with a null anchor. A list loaded with dates stands only
 * for them, so clearing the dates hands it back to the calendar; the list the
 * user had before typing dates in the editor comes back instead.
 */

import type { SalesAssumptions, SimulationAssumptions } from "@/api/generated/models";

import { bakridFestivalMonths } from "./bakrid-calendar";

const YEAR_MONTH = /^(\d{4})-(0[1-9]|1[0-2])$/;

/** A calendar month the engine can place (YYYY-MM, years 1900-2200). */
export function isYearMonth(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const match = YEAR_MONTH.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  return year >= 1900 && year <= 2200;
}

/** Signed whole months from one calendar month to another (2026-11 → 2027-03 is 4). */
export function monthsBetween(from: string, to: string): number {
  const [fromYear, fromMonth] = from.split("-").map(Number);
  const [toYear, toMonth] = to.split("-").map(Number);
  return (toYear - fromYear) * 12 + (toMonth - fromMonth);
}

/** The calendar month of a simulation month (month 1 = `start`). */
export function yearMonthAt(start: string, month: number): string {
  const [year, startMonth] = start.split("-").map(Number);
  const total = year * 12 + (startMonth - 1) + (month - 1);
  return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, "0")}`;
}

/** The same calendar months counted from another start month. A month that
 * falls before the new start leaves the list. */
export function shiftFestivalMonths(months: readonly number[], from: string, to: string): number[] {
  const shift = monthsBetween(from, to);
  return months.map((month) => month - shift).filter((month) => month >= 1);
}

/**
 * Where the document's festival months come from:
 * - "dates": confirmed festival dates;
 * - "auto": the embedded Bakrid calendar (anchored, or not yet worked out);
 * - "custom": the user's own list ([] included: no festival months).
 */
export type FestivalSource = "dates" | "auto" | "custom";

export function festivalSource(sales: SalesAssumptions | undefined): FestivalSource {
  if (sales?.festival_date_overrides != null) return "dates";
  const months = sales?.festival_sale_months;
  if (months == null || isYearMonth(sales?.festival_months_anchor)) return "auto";
  return "custom";
}

/** A non-empty list with an explicit null anchor: the user's own months (or
 * the months the server worked out from confirmed dates, which stay on the
 * same calendar months too). The Planner re-counts such a list from a saved
 * plan's own start month to the plan's. A list with no anchor key at all
 * comes from a document older than the key; the server infers its origin
 * (the Bakrid calendar of the document's own start month or of 2026-08, else
 * the user's), so it is sent untouched. */
export function isOwnFestivalList(sales: SalesAssumptions | undefined): boolean {
  return (
    sales?.festival_months_anchor === null &&
    Array.isArray(sales.festival_sale_months) &&
    sales.festival_sale_months.length > 0
  );
}

/** Whether a document as the server sent it (defaults, a saved scenario, a
 * calibration) holds the list the server worked out from its confirmed
 * festival dates: they are set ([] included), and the server saves the
 * dates' months as the list, with a null anchor. */
export function festivalListFromDates(document: SimulationAssumptions | null | undefined): boolean {
  return Array.isArray(document?.sales?.festival_date_overrides);
}

/** The user's own festival list as it stood before a run of start-month
 * moves in the editor, with the start month it counts from. */
export type FestivalFrame = { readonly start: string; readonly months: readonly number[] };

function sameMonths(a: readonly number[], b: readonly number[]): boolean {
  return a.length === b.length && a.every((month, index) => month === b[index]);
}

/**
 * The frame the editor re-counts the user's own festival list from when the
 * start month moves away from `start` (planning-01):
 * - `remembered`, while the list is still exactly what it gives for `start`
 *   (start-month moves are the only edits that write that). So a month a
 *   move dropped, because it fell before the plan, comes back when the start
 *   moves back, also after a move that dropped every month and left [];
 * - otherwise the list itself, counted from `start`. An empty list too: it
 *   stays empty wherever the start moves;
 * - `remembered` unchecked while `start` is half-typed, so the next real
 *   start month is counted from the right month.
 *
 * Own lists only: an explicit null anchor (confirmed dates set or not, so the
 * list dates typed in this session stand in for is still right when they are
 * cleared). null for the embedded calendar's list, a list not worked out yet,
 * a document older than the anchor key (the server works all of those out),
 * or when there is no start month to count from. The editor forgets
 * `remembered` when the list is typed, customized or reset, and on every
 * whole-editor load.
 */
export function festivalFrameFor(
  remembered: FestivalFrame | null,
  sales: SalesAssumptions | undefined,
  start: string | undefined,
): FestivalFrame | null {
  const months = sales?.festival_sale_months;
  if (sales?.festival_months_anchor !== null || !Array.isArray(months)) return null;
  if (remembered !== null) {
    if (!isYearMonth(start)) return remembered;
    if (sameMonths(shiftFestivalMonths(remembered.months, remembered.start, start), months))
      return remembered;
  }
  return isYearMonth(start) ? { start, months: [...months] } : null;
}

/** The calendar months the embedded Bakrid calendar prices in a plan from
 * `start` over `horizon` months: the months an auto list (anchored, or not
 * worked out yet) is worked out to for the run. The list the editor holds was
 * worked out for its anchor and the horizon at load, so it can miss a Bakrid
 * the plan's own window reaches (a longer horizon, a later start); these
 * months never do. [] while the start month is half-typed. */
export function bakridYearMonths(start: string | undefined, horizon: number): string[] {
  if (!isYearMonth(start)) return [];
  return bakridFestivalMonths(start, horizon).map((month) => yearMonthAt(start, month));
}
