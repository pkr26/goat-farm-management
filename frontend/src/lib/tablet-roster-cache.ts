/**
 * The shared tablet's saved name list (security-02, UI-047).
 *
 * The tablet's tap-your-name screen depends on GET /api/auth/worker-roster.
 * When that read is throttled (429) or cannot reach the server (no signal, or
 * a 5xx), the tablet shows the names it saved the last time they loaded, so
 * the PIN pad stays one tap away: PIN sign-in is a separate request that the
 * roster's budget does not cover.
 *
 * Only the pinned farm's pages are kept (the names this tablet already showed
 * publicly), keyed by the page's cursor. Saving another farm's page drops the
 * first farm's, unpinning clears it, and an empty page replaces the saved one
 * so a name the server stopped listing is not shown again. Everything is
 * validated on read and every storage call is wrapped: a blocked, full or
 * corrupted store reads as "no saved names" and never throws.
 */

import type { WorkerRosterEntryOut, WorkerRosterOut } from "@/api/generated/models";
import { safeStorage } from "@/lib/safe-storage";

export const TABLET_ROSTER_STORAGE_KEY = "herdly.tabletRoster.v1";

/** The roster's page size ceiling (backend worker_roster limit le=100). */
const MAX_PAGE_ITEMS = 100;
/** A tablet pages through at most this many saved pages (100 names each). */
const MAX_SAVED_PAGES = 50;
const MAX_NAME_LENGTH = 255;

export type SavedRosterPage = {
  items: WorkerRosterEntryOut[];
  next_after_membership_id: number | null;
};

type SavedRoster = { v: 1; farmId: number; pages: Record<string, SavedRosterPage> };

function positiveId(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

function validPage(value: unknown): SavedRosterPage | null {
  if (value === null || typeof value !== "object") return null;
  const page = value as Record<string, unknown>;
  const next = page.next_after_membership_id;
  if (next !== null && !positiveId(next)) return null;
  if (!Array.isArray(page.items) || page.items.length > MAX_PAGE_ITEMS) return null;
  const items: WorkerRosterEntryOut[] = [];
  for (const raw of page.items) {
    if (raw === null || typeof raw !== "object") return null;
    const entry = raw as Record<string, unknown>;
    if (
      !positiveId(entry.membership_id) ||
      typeof entry.display_name !== "string" ||
      entry.display_name.length === 0 ||
      entry.display_name.length > MAX_NAME_LENGTH
    ) {
      return null;
    }
    items.push({ membership_id: entry.membership_id, display_name: entry.display_name });
  }
  return { items, next_after_membership_id: next };
}

function readSaved(): SavedRoster | null {
  try {
    const raw = safeStorage("local")?.getItem(TABLET_ROSTER_STORAGE_KEY) ?? null;
    if (raw === null) return null;
    const parsed: unknown = JSON.parse(raw);
    if (parsed === null || typeof parsed !== "object") return null;
    const saved = parsed as Record<string, unknown>;
    if (saved.v !== 1 || !positiveId(saved.farmId)) return null;
    if (saved.pages === null || typeof saved.pages !== "object" || Array.isArray(saved.pages)) {
      return null;
    }
    return { v: 1, farmId: saved.farmId, pages: saved.pages as Record<string, SavedRosterPage> };
  } catch {
    return null;
  }
}

/** Keep the page the tablet just showed, for its pinned farm and cursor. */
export function saveRosterPage(farmId: number, cursor: number, page: WorkerRosterOut): void {
  try {
    const storage = safeStorage("local");
    if (storage === null || !positiveId(farmId)) return;
    const fresh = validPage({
      items: page.items,
      next_after_membership_id: page.next_after_membership_id ?? null,
    });
    if (fresh === null) return;
    const saved = readSaved();
    let pages = saved !== null && saved.farmId === farmId ? { ...saved.pages } : {};
    const key = String(cursor);
    if (!Object.hasOwn(pages, key) && Object.keys(pages).length >= MAX_SAVED_PAGES) pages = {};
    pages[key] = fresh;
    const next: SavedRoster = { v: 1, farmId, pages };
    storage.setItem(TABLET_ROSTER_STORAGE_KEY, JSON.stringify(next));
  } catch {
    /* a full or blocked store keeps whatever it had */
  }
}

/** The saved page for this farm and cursor, or null when there is none with
 * a name on it (or the entry is not one this module wrote). */
export function readSavedRosterPage(farmId: number, cursor: number): SavedRosterPage | null {
  const saved = readSaved();
  if (saved === null || saved.farmId !== farmId) return null;
  const key = String(cursor);
  const page = validPage(Object.hasOwn(saved.pages, key) ? saved.pages[key] : null);
  return page !== null && page.items.length > 0 ? page : null;
}

/** Forget the saved names (the tablet left its farm). */
export function clearSavedRoster(): void {
  try {
    safeStorage("local")?.removeItem(TABLET_ROSTER_STORAGE_KEY);
  } catch {
    /* nothing persisted */
  }
}
