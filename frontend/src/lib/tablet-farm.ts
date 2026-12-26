/**
 * The shed tablet's farm pin (`herdly.tabletFarm`).
 *
 * One-time manager setup on /worker/login pins a shared tablet to its farm;
 * only that setup writes the key (writeTabletFarmId), and only the roster's
 * manager link removes it, after the server has released the tablet (UI-046,
 * security-02). Nothing else may write or clear it: a sign-out never unpins.
 *
 * It lives in lib (duties-06) so the app shell can tell a pinned shed tablet
 * from a personal device: there, Logout goes to the PIN pad (/worker/login),
 * because the email/password page is no use to a PIN-only worker and an
 * installed tablet has no address bar to reach the pad.
 */

import { safeStorage } from "@/lib/safe-storage";

/** One-time manager setup pins the tablet's farm (worker login page). */
export const TABLET_FARM_STORAGE_KEY = "herdly.tabletFarm";

/** The farm this tablet is pinned to, or null for an unpinned device, a
 * corrupt value or blocked site data. */
export function readTabletFarmId(): number | null {
  try {
    const raw = safeStorage("local")?.getItem(TABLET_FARM_STORAGE_KEY) ?? null;
    if (raw === null) return null;
    const value = Number(raw);
    return Number.isSafeInteger(value) && value > 0 ? value : null;
  } catch {
    return null;
  }
}

/** Persist the tablet's farm after a manager picks it in the setup flow. A
 * blocked/corrupted store simply leaves the tablet unpinned: the next load
 * falls back to the setup screen instead of a half-pinned roster. */
export function writeTabletFarmId(farmId: number): boolean {
  try {
    const storage = safeStorage("local");
    if (storage === null || !Number.isSafeInteger(farmId) || farmId <= 0) return false;
    storage.setItem(TABLET_FARM_STORAGE_KEY, String(farmId));
    return storage.getItem(TABLET_FARM_STORAGE_KEY) === String(farmId);
  } catch {
    return false;
  }
}

/** Where an explicit Logout lands: the PIN pad on a pinned shed tablet, the
 * email/password page anywhere else (duties-06). */
export function logoutDestination(): "/worker/login" | "/login" {
  return readTabletFarmId() !== null ? "/worker/login" : "/login";
}
