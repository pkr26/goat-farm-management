"use client";

/**
 * Auth + active-farm state. The access token lives in memory (api-client);
 * on first load we silently try /api/auth/refresh (httpOnly cookie). The
 * selected farm persists in localStorage and is sent as X-Farm-Id.
 *
 * Sign-out is durable (security-07): a logout the server never answered
 * leaves a pending-revocation marker (lib/pending-revocation.ts). While it
 * exists the app never refreshes; it revokes the cookie instead, at launch,
 * on 'online' and when the page becomes visible again.
 */

import { useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import type { FarmOut, UserOut } from "@/api/generated/models";
import {
  ApiError,
  apiFetch,
  authSessionEpochValue,
  logoutCurrentSession,
  refreshSession,
  refreshSessionDetailed,
  revokeRefreshCookieOnly,
  setAccessToken,
  setCurrentFarmId,
  setOnAuthFailure,
} from "@/lib/api-client";
import { clearPersistedIdempotencyRequestState, randomIdempotencyKey } from "@/lib/idempotent-request";
import { clearWorkerOutboxBackoff } from "@/lib/worker-outbox";
import { endOfflineShift } from "@/lib/worker-offline-shift";
import { safeStorage } from "@/lib/safe-storage";
import { setActiveFarmTimezone } from "@/lib/format";
import {
  beginPendingRevocationAttempt,
  clearPendingRevocation,
  readPendingRevocation,
  writePendingRevocation,
} from "@/lib/pending-revocation";

// Raw auth responses stay anchored to generated contract models so backend
// schema drift breaks tsc here instead of silently diverging.
export type SessionUser = UserOut;
export type FarmEntry = FarmOut;

// Bootstrap retry budget for TRANSIENT refresh failures only.
const BOOTSTRAP_REFRESH_ATTEMPTS = 3;
const failedEstablishmentEpochs = new WeakMap<object, number>();

/** A rejected sign-in may have cleared its own staged session. This lets its
 * form release the attempt after that intentional epoch change, while an
 * unrelated/newer session still invalidates every old continuation. */
export function failedSessionEstablishmentEpoch(error: unknown): number | null {
  return error !== null && typeof error === "object"
    ? failedEstablishmentEpochs.get(error) ?? null : null;
}

/** Why the signed-in person has no farm list on screen (security-11).
 * "unavailable": the farm list read after a sign-in or a reload failed for a
 * reason a retry can fix, so the session was kept. */
export type FarmsError = "unavailable";

/** Error names of a farm-list read that never got the server's answer: no
 * connection (fetch's TypeError), the request's own deadline (TimeoutError,
 * or AbortError where a browser drops the abort reason), a page that was not
 * this API's JSON where the list was due (SyntaxError: a captive portal's
 * sign-in page), and a busy auth-cookie lock. */
const TRANSIENT_FARM_LIST_ERROR_NAMES: ReadonlySet<string> = new Set([
  "TypeError",
  "TimeoutError",
  "AbortError",
  "SyntaxError",
  "AuthCookieCoordinationError",
]);

/** security-11: did the farm-list read fail for a reason a retry can fix? A
 * transport failure, a 5xx (a restart or a rolling deploy), 408 or 429 (the
 * edge's shared /api/auth limit) says nothing about the session, so it is
 * kept. Every other answer (401, 403, 404, ...) is the server's refusal. A
 * 401 whose refresh the server rejected never gets here: the API client has
 * already ended the session (onAuthFailure) and the epoch check comes first. */
function isTransientFarmListFailure(error: unknown): boolean {
  if (error instanceof ApiError) {
    return error.status >= 500 || error.status === 408 || error.status === 429;
  }
  if (error === null || typeof error !== "object" || !("name" in error)) return false;
  const name = (error as { name?: unknown }).name;
  return typeof name === "string" && TRANSIENT_FARM_LIST_ERROR_NAMES.has(name);
}

export interface SignOutOptions {
  /** Revoke only this bearer's family (the cookie-free tablet setup). */
  sessionOnly?: boolean;
  /** The sign-in page to land on (duties-06): a pinned shed tablet's Logout
   * goes to the PIN pad, since PIN-only workers cannot use the email form.
   * Only the two public sign-in pages; the default is /login. */
  redirectTo?: "/login" | "/worker/login";
}

export interface AuthState {
  user: SessionUser | null;
  farms: FarmEntry[];
  farmId: number | null;
  /** security-11: "unavailable" while the person is signed in but the farm
   * list could not be read after the sign-in or the reload (no connection, a
   * timeout, a 5xx, 408 or 429). farms is then empty and farmId null, which
   * does NOT mean the account has no farms: pages offer Retry (refreshFarms,
   * which clears it once the list loads) and Sign out instead of creating a
   * farm. Null otherwise. */
  farmsError: FarmsError | null;
  loading: boolean;
  selectFarm: (farmId: number, timezone?: string) => void;
  signIn: (accessToken: string, user: SessionUser, options?: { sessionOnly?: boolean }) => Promise<void>;
  signOut: (options?: SignOutOptions) => Promise<void>;
  refreshFarms: () => Promise<void>;
  /** Replace the in-memory user after a self-service change (e.g. the
   *  must-change-password flag clearing on rotation) without re-running
   *  session establishment. */
  updateUser: (user: SessionUser) => void;
  /** Synchronous read of the freshest membership list. React state only
   *  updates on re-render, but a login continuation needs the list its own
   *  signIn call just committed — e.g. to skip a farmless account's doomed
   *  /api/auth/permissions request (no X-Farm-Id → 422). */
  getFarms: () => FarmEntry[];
  /** Synchronous read of farmsError, for the same continuations: an empty
   *  getFarms() right after signIn is either a farmless account or a list
   *  that could not be read. */
  getFarmsError: () => FarmsError | null;
}

const AuthContext = createContext<AuthState | null>(null);
const FARM_STORAGE_KEY = "goatfarm.farmId";
const AUTH_EVENT_STORAGE_KEY = "goatfarm.authEvent";
const AUTH_BROADCAST_CHANNEL = "goatfarm.auth";
const AUTH_LOGOUT_EVENT_PREFIX = "logout:";
let authEventSequence = 0;
const PUBLIC_PATHS = ["/login", "/register", "/worker/login", "/worker/offline"];

/**
 * Forced and cross-tab logout returns worker surfaces to the PIN pad. PIN-only
 * workers cannot use the manager password form. Explicit sign-out keeps its
 * caller-selected destination.
 */
function forcedLogoutDestination(currentPathname: string): "/worker/login" | "/login" {
  return currentPathname.startsWith("/worker") ? "/worker/login" : "/login";
}

/** Site data can be blocked for the origin or over quota, and the realm is
 * missing under SSR. The farm selection is a convenience — degrade to
 * "nothing persisted" rather than throwing out of a session transition. The
 * guarded realm accessor is shared: lib/safe-storage.ts. */
function readStoredFarmId(): number | null {
  try {
    const raw = safeStorage("local")?.getItem(FARM_STORAGE_KEY) ?? null;
    if (raw === null) return null;
    const stored = Number(raw);
    return Number.isSafeInteger(stored) && stored > 0 ? stored : null;
  } catch {
    return null;
  }
}

function writeStoredFarmId(id: number): void {
  try {
    safeStorage("local")?.setItem(FARM_STORAGE_KEY, String(id));
  } catch {
    /* blocked or over quota: the selection just won't survive a reload */
  }
}

function clearStoredFarmId(): void {
  try {
    safeStorage("local")?.removeItem(FARM_STORAGE_KEY);
  } catch {
    /* nothing was persisted to clear */
  }
}

/** Publish session death independently of farm selection. Removing an
 * already-absent farm key emits no storage event, so farmless accounts need
 * their own always-changing signal. BroadcastChannel covers browsers where
 * site storage is blocked; the storage event remains the broad fallback. */
function publishCrossTabLogout(): void {
  authEventSequence += 1;
  let event = `${AUTH_LOGOUT_EVENT_PREFIX}${Date.now()}:${authEventSequence}`;
  try {
    // A reloaded sender may be unable to read the previous marker even when
    // writes work. A fresh nonce prevents equal bytes suppressing its event.
    // The shared generator also supports plain HTTP via getRandomValues.
    event += `:${randomIdempotencyKey()}`;
  } catch {
    try {
      // Without entropy or readable metadata, a removal makes the following
      // nonempty write observable even if a reloaded realm repeats its bytes.
      safeStorage("local")?.removeItem(AUTH_EVENT_STORAGE_KEY);
    } catch {
      try {
        // Some storage wrappers permit writes while removal is blocked. The
        // receiver ignores an empty marker; the next nonempty write still
        // changes native storage even when a reloaded realm repeats its bytes.
        safeStorage("local")?.setItem(AUTH_EVENT_STORAGE_KEY, "");
      } catch {
        /* A blocked reset must not prevent the write or broadcast below. */
      }
    }
  }
  try {
    const storage = safeStorage("local");
    try {
      // A reloaded realm resets the sequence. If the clock has not advanced,
      // writing the previous bytes would suppress the browser storage event.
      if (storage?.getItem(AUTH_EVENT_STORAGE_KEY) === event) event += ":repeat";
    } catch {
      /* A blocked read must not prevent the existing write attempt. */
    }
    storage?.setItem(AUTH_EVENT_STORAGE_KEY, event);
  } catch {
    /* BroadcastChannel below may still be available. */
  }
  try {
    if (typeof BroadcastChannel === "undefined") return;
    const channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL);
    channel.postMessage(event);
    channel.close();
  } catch {
    /* The visibility-validation fallback handles fully blocked environments. */
  }
}

// A key REMOVAL is the cross-tab signal for "the session is dead — mirror the teardown"
// (signOut / clearSession both remove the key). A farm revocation must broadcast
// something else entirely: "this selection is gone but the session lives". Tombstoning
// the value instead of removing it lets the storage listener tell the two apart, so a
// revoked membership sends the other tabs to /farm-select instead of destroying valid
// sessions. readStoredFarmId already treats the tombstone as "no selection" because
// Number("revoked:…") is NaN.
const FARM_STORAGE_REVOKED_PREFIX = "revoked:";

function writeStoredFarmRevoked(id: number): void {
  try {
    safeStorage("local")?.setItem(
      FARM_STORAGE_KEY,
      `${FARM_STORAGE_REVOKED_PREFIX}${id}`,
    );
  } catch {
    /* blocked or over quota: the tombstone just won't persist */
  }
}

function revokedFarmIdFromStorage(value: string | null): number | null {
  if (value === null || !value.startsWith(FARM_STORAGE_REVOKED_PREFIX)) {
    return null;
  }
  const stored = Number(value.slice(FARM_STORAGE_REVOKED_PREFIX.length));
  return Number.isSafeInteger(stored) && stored > 0 ? stored : null;
}

/** This tab's own read of the revoke tombstone (storage events only fire in
 * OTHER tabs, so a freshly opened tab must look at the raw value itself). */
function readStoredFarmRevokedId(): number | null {
  try {
    return revokedFarmIdFromStorage(
      safeStorage("local")?.getItem(FARM_STORAGE_KEY) ?? null,
    );
  } catch {
    return null;
  }
}

function isAuthSessionChangedError(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    (error as { name?: unknown }).name === "AuthSessionChangedError"
  );
}

/** Revoke the installed session's refresh cookie and REMEMBER the attempt
 * until the server answers it (security-07). The marker is written before
 * the request, and only a definitive answer clears it; a network error, a
 * timeout or a 5xx keeps it, so the next launch revokes the cookie instead
 * of refreshing it. Call synchronously before the local teardown: the
 * request captures the installed bearer at call time. Never rejects. */
function revokeDurably(userId: number | null): Promise<void> {
  const marker = writePendingRevocation(userId);
  const endAttempt = beginPendingRevocationAttempt();
  return logoutCurrentSession()
    .then(async (outcome) => {
      if (outcome === "definitive") {
        clearPendingRevocation(marker);
      } else if (outcome === "cookie-mismatch") {
        // The jar holds another session's cookie (signed in from another
        // tab, which this sign-out has just signed out too). Revoke it by
        // itself; the marker stays until that is answered.
        await revokeRefreshCookieOnly();
      }
    })
    .catch(() => {})
    .finally(endAttempt);
}

/** Finish a pending revocation when the browser can reach the server. A
 * cookie-only logout; never a refresh. */
function retryPendingRevocation(): void {
  if (typeof navigator !== "undefined" && navigator.onLine === false) return;
  if (readPendingRevocation() === null) return;
  void revokeRefreshCookieOnly().catch(() => {});
}

function providerUnmountedError(): Error {
  const error = new Error("The authentication provider was unmounted.");
  error.name = "AbortError";
  return error;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUserState] = useState<SessionUser | null>(null);
  // Cross-tab events can arrive after a session commits but before React's
  // passive effects. Publish this identity together with the state update.
  const userRef = useRef<SessionUser | null>(null);
  const [farms, setFarms] = useState<FarmEntry[]>([]);
  const farmsRef = useRef<FarmEntry[]>([]);
  const [farmId, setFarmIdState] = useState<number | null>(null);
  // Keep the live choice independently of localStorage. Persistence is only
  // a convenience and may be blocked; an in-flight membership refresh must
  // not revert a farm the operator selected while that request was running.
  const farmIdRef = useRef<number | null>(null);
  // security-11: "signed in, farms unavailable". The ref serves getFarmsError
  // for continuations that run before React re-renders.
  const [farmsError, setFarmsErrorState] = useState<FarmsError | null>(null);
  const farmsErrorRef = useRef<FarmsError | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  // Guards the forced-logout path: N concurrent 401s with a failed refresh
  // must run the cleanup once, not N times.
  const forcedLogout = useRef(false);
  // React 19 Strict Mode fires the mount effect twice in dev; refresh tokens
  // are one-time-use, so the second /api/auth/refresh would 401 and its
  // finally block would flip loading=false before the first call's
  // refreshFarms had a chance to set farmId — misfiring the /farm-select
  // redirect. Guard the initial refresh to at most one in-flight call.
  const initialRefreshStarted = useRef(false);
  // Explicit session operations outrank the one-shot bootstrap, including
  // an exit before its first passive effect. Lifecycle replay alone does not.
  const bootstrapSuperseded = useRef(false);
  const explicitSessionPending = useRef(false);
  const mounted = useRef(true);
  // Latest-wins fence for explicit membership refreshes. Two reads can
  // observe different server snapshots and arrive in reverse order.
  const farmRefreshGeneration = useRef(0);
  // Identity establishment and membership snapshots have related but
  // distinct ownership. An explicit refresh may supersede an establishment's
  // older farm list, but it cannot commit the staged token's UserOut itself.
  const sessionEstablishmentGeneration = useRef(0);
  // Starting a newer refresh is not the same as successfully applying it. An
  // establishment may use its older-but-valid list as a fallback while that
  // refresh is pending or after it fails; only a committed newer snapshot
  // suppresses the establishment list permanently.
  const appliedFarmGeneration = useRef(0);
  const signedOutRedirectIntent = useRef<string | null>(null);
  const signOutFlight = useRef<{
    /** Epoch immediately after this flight cleared its owning session. */
    teardownEpoch: number;
    task: Promise<void>;
  } | null>(null);

  const commitUser = useCallback((next: SessionUser | null) => {
    userRef.current = next;
    setUserState(next);
  }, []);

  const commitFarmsError = useCallback((next: FarmsError | null) => {
    farmsErrorRef.current = next;
    setFarmsErrorState(next);
  }, []);

  useEffect(() => {
    // React Strict Mode rehearses cleanup/setup without discarding refs.
    mounted.current = true;
    return () => {
      mounted.current = false;
      farmRefreshGeneration.current += 1;
      sessionEstablishmentGeneration.current += 1;
      // Lifecycle rehearsal cancels the explicit establishment too. It must
      // not leave a render gate owned by an operation that cannot commit.
      if (explicitSessionPending.current) {
        explicitSessionPending.current = false;
        setLoading(false);
      }
    };
  }, []);

  const selectFarm = useCallback(
    (id: number, timezone?: string) => {
      if (!mounted.current) return;
      // Cancel in-flight queries BEFORE clearing: cache keys are URL-only
      // (no farm id), so any request that was already on the wire with the
      // OLD X-Farm-Id header would otherwise resolve into the fresh cache
      // and briefly render previous-farm data.
      queryClient.cancelQueries();
      queryClient.clear();
      farmIdRef.current = id;
      setFarmIdState(id);
      setCurrentFarmId(String(id));
      // FarmOut.timezone is required on the generated contract, so the
      // cached entry carries the authoritative zone without a local widen.
      const selected = farmsRef.current.find((farm) => farm.id === id);
      setActiveFarmTimezone(timezone ?? selected?.timezone);
      writeStoredFarmId(id);
    },
    [queryClient],
  );

  /** Tear down credentials, views, and the cached shift on every session
   * exit. Saved actions retain their original actor/farm and idempotency key;
   * the next user cannot view or send them. Only a server acknowledgement
   * settles an action. A logout never deletes unresolved field work. */
  const clearSession = useCallback(
    (alreadyClearedEpoch?: number) => {
      bootstrapSuperseded.current = true;
      explicitSessionPending.current = false;
      farmRefreshGeneration.current += 1;
      sessionEstablishmentGeneration.current += 1;
      queryClient.clear();
      clearPersistedIdempotencyRequestState();
      // API auth-failure producers already ended this exact credential epoch.
      // A public exit still invalidates a refresh when its token is already null.
      if (alreadyClearedEpoch === undefined || alreadyClearedEpoch !== authSessionEpochValue()) {
        setAccessToken(null);
      }
      setCurrentFarmId(null);
      setActiveFarmTimezone(null);
      commitUser(null);
      // An explicit exit owns the render gate even before bootstrap starts.
      setLoading(false);
      farmsRef.current = [];
      setFarms([]);
      farmIdRef.current = null;
      setFarmIdState(null);
      commitFarmsError(null);
      // Last, so the in-memory teardown above can never be left half applied.
      clearStoredFarmId();
      // Pending actor/farm scoped writes survive every session teardown.
      // Clearing identity and query state prevents the next worker from
      // seeing/replaying them; deletion is not a prerequisite for handover.
      // The 429 drain backoff belongs to the session either way — leaving it
      // set would gate the next actor's first drain behind the previous
      // actor's Retry-After hint.
      clearWorkerOutboxBackoff();
      void endOfflineShift().catch(() => {});
    },
    [queryClient, commitUser, commitFarmsError],
  );

  /** security-11: forget a session in THIS tab only. A reload whose farm list
   * the server refused (a 403, a tablet session whose farm is gone) revoked
   * nothing, and the cookie it just refreshed still works, so the session's
   * shared state is not this tab's to destroy: the farm choice (whose removal
   * every other tab reads as a sign-out), the retry keys of ambiguous saves,
   * the offline shift and the outbox backoff all stay, and nothing is
   * broadcast. A session the server rejects outright is ended for every tab
   * by the API client's auth-failure handler instead. */
  const forgetSessionInThisTab = useCallback(() => {
    farmRefreshGeneration.current += 1;
    sessionEstablishmentGeneration.current += 1;
    queryClient.cancelQueries();
    queryClient.clear();
    setAccessToken(null);
    setCurrentFarmId(null);
    setActiveFarmTimezone(null);
    commitUser(null);
    farmsRef.current = [];
    setFarms([]);
    farmIdRef.current = null;
    setFarmIdState(null);
    commitFarmsError(null);
  }, [queryClient, commitUser, commitFarmsError]);

  const signOut = useCallback((options?: SignOutOptions): Promise<void> => {
    if (!mounted.current) return Promise.resolve();
    const existingFlight = signOutFlight.current;
    // Coalesce duplicate requests only while the locally signed-out session
    // created by that flight is still current. A new sign-in advances the
    // auth epoch; its later sign-out must not be swallowed by an older,
    // slow /logout request that is still waiting on the network.
    if (
      existingFlight &&
      existingFlight.teardownEpoch === authSessionEpochValue()
    ) {
      return existingFlight.task;
    }
    // Suppress the generic signed-out redirect effect for this explicit
    // transition; signOut owns the one navigation below.
    forcedLogout.current = true;
    publishCrossTabLogout();
    // Fire the revocation while the bearer token is still installed, but
    // never block local teardown on it. A request that neither resolves nor
    // rejects would otherwise leave a shared terminal signed in. A cookie
    // sign-out is durable (security-07): if the server never answers, the
    // pending marker keeps the cookie from being refreshed and revokes it
    // later. The cookie-free tablet setup revokes only its own bearer family
    // and leaves the cookie, and any pending revocation, untouched.
    const revoked: Promise<void> = options?.sessionOnly
      ? apiFetch("/api/auth/logout-session", { method: "POST" }).then(() => undefined, () => {
        /* the exact bearer family may already be gone */
      })
      : revokeDurably(userRef.current?.id ?? null);
    clearSession();
    // The destination changes nothing above: the revocation is the same
    // durable one, and the tablet's farm pin is never touched (only a
    // manager unpins a tablet, security-02).
    router.replace(options?.redirectTo === "/worker/login" ? "/worker/login" : "/login");
    const task = (async () => {
      await revoked;
    })();
    const flight = { teardownEpoch: authSessionEpochValue(), task };
    signOutFlight.current = flight;
    const release = () => {
      if (signOutFlight.current === flight) signOutFlight.current = null;
    };
    void task.then(release, release);
    return task;
  }, [router, clearSession]);

  const applyFarmList = useCallback((list: FarmEntry[]) => {
    if (!mounted.current) return;
    // The list loaded: the farms are known again (security-11).
    commitFarmsError(null);
    farmsRef.current = list;
    setFarms(list);
    const preferred = farmIdRef.current ?? readStoredFarmId();
    if (preferred === null && list.length > 0) {
      if (readStoredFarmRevokedId() !== null) {
        // A revoke tombstone says "your farm was revoked — choose explicitly"
        // in EVERY tab, including one opened after the revocation. Falling
        // back to list[0] here would auto-land this tab on a farm the
        // revoked tab deliberately refused to enter, splitting the tabs
        // across farms. farmId stays null so the shell sends everyone to
        // /farm-select; the tombstone is consumed by the explicit selection
        // that follows (selectFarm overwrites the key) or by sign-out
        // teardown — never by removeItem, which other tabs read as a
        // session teardown.
        queryClient.cancelQueries();
        queryClient.clear();
        setCurrentFarmId(null);
        setActiveFarmTimezone(null);
        return;
      }
      // No choice exists anywhere (first sign-in on this device): the
      // server's ordering is the only signal, so auto-select list[0] and let
      // single-farm operators skip the picker entirely.
      const [first] = list;
      selectFarm(first.id, first.timezone);
      return;
    }
    const valid = preferred === null ? undefined : list.find((f) => f.id === preferred);
    if (valid) {
      selectFarm(valid.id, valid.timezone);
      return;
    }
    // The preferred farm was revoked (or the list emptied entirely). A farm
    // transition is still happening: abort and drop URL-only query keys
    // before an old-farm response can repopulate them, and tombstone the
    // now-invalid persisted selection so other tabs learn the farm was
    // revoked without mistaking it for a session teardown. Deliberately do
    // NOT fall back to list[0] — silently landing the operator in a farm
    // they never chose invites acting on the wrong herd's data. farmId
    // stays null, so the app shell redirects to /farm-select and the
    // membership list rendered above makes the choice an explicit one.
    queryClient.cancelQueries();
    queryClient.clear();
    farmIdRef.current = null;
    setFarmIdState(null);
    setCurrentFarmId(null);
    setActiveFarmTimezone(null);
    if (preferred !== null) writeStoredFarmRevoked(preferred);
  }, [queryClient, selectFarm, commitFarmsError]);

  const refreshFarms = useCallback(async () => {
    if (!mounted.current) return;
    const generation = ++farmRefreshGeneration.current;
    let list: FarmEntry[];
    try {
      list = await apiFetch<FarmEntry[]>("/api/auth/farms");
    } catch (error) {
      // A superseded failure is no longer actionable: a newer refresh owns
      // both the displayed list and any error UI its caller might show.
      if (!mounted.current || generation !== farmRefreshGeneration.current) return;
      throw error;
    }
    if (!mounted.current || generation !== farmRefreshGeneration.current) return;
    appliedFarmGeneration.current = generation;
    applyFarmList(list);
  }, [applyFarmList]);

  /** Stage a token only long enough to discover its farms, then commit the
   * React session atomically.
   *
   * security-11: a farm-list read that fails for a reason a retry can fix (no
   * connection, a timeout, a 5xx, 408 or 429; see isTransientFarmListFailure)
   * still commits the session, with no farm and farmsError "unavailable",
   * and resolves. Nothing is revoked and nothing shared is touched.
   *
   * Any other failure is the server's refusal. `revokeOnFailure` (the
   * interactive sign-ins) then revokes the new session and tears it down; the
   * reload's establishment (false) forgets it in this tab only. Both reject. */
  const establishSession = useCallback(
    async (accessToken: string, u: SessionUser, revokeOnFailure: boolean, sessionOnly = false) => {
      if (!mounted.current) throw providerUnmountedError();
      // Any membership read started by the previous session is stale even if
      // it later happens to resolve with a superficially valid list.
      const establishmentGeneration = ++sessionEstablishmentGeneration.current;
      const farmGeneration = ++farmRefreshGeneration.current;
      setAccessToken(accessToken, u.id);
      // Read AFTER installing the token: setAccessToken is what bumps the
      // epoch, so capturing it earlier would make every call supersede itself
      // and permanently skip the teardown below.
      const ownedEpoch = authSessionEpochValue();
      try {
        // One transient failure of the post-login farms read must not destroy the
        // just-created session. Retry once before any teardown path runs.
        let list: FarmEntry[];
        try {
          list = await apiFetch<FarmEntry[]>("/api/auth/farms");
        } catch (retryable) {
          if (
            !mounted.current ||
            establishmentGeneration !== sessionEstablishmentGeneration.current ||
            isAuthSessionChangedError(retryable) ||
            authSessionEpochValue() !== ownedEpoch
          ) {
            throw retryable;
          }
          await new Promise((resolve) => setTimeout(resolve, 750));
          list = await apiFetch<FarmEntry[]>("/api/auth/farms");
        }
        if (!mounted.current) throw providerUnmountedError();
        // A newer establishment owns both identity and membership. An
        // explicit refresh owns only the membership snapshot: it must not
        // strand this staged token with the previous (or no) React user.
        if (
          establishmentGeneration !== sessionEstablishmentGeneration.current
        ) return;
        commitUser(u);
        if (
          farmGeneration !== farmRefreshGeneration.current &&
          appliedFarmGeneration.current > farmGeneration
        ) return;
        appliedFarmGeneration.current = farmGeneration;
        applyFarmList(list);
      } catch (error) {
        if (
          !mounted.current ||
          establishmentGeneration !== sessionEstablishmentGeneration.current ||
          isAuthSessionChangedError(error) ||
          authSessionEpochValue() !== ownedEpoch
        ) {
          // A newer establishment or session already superseded this
          // call (e.g. a second sign-in raced this one's farms fetch); that
          // newer owner controls clearSession/revoke, so tearing down here
          // would destroy its state.
          // The error name alone is not enough: a transport failure or a
          // broken body stream rejects before any epoch assert can run, so
          // compare the epoch directly as well.
          throw error;
        }
        if (isTransientFarmListFailure(error)) {
          // security-11: the server said nothing about this session (no
          // connection, a timeout, a 5xx while it restarts, 408, or 429 from
          // the edge's shared /api/auth limit). Keep it: commit the person
          // with no farm yet, and say the farms are unavailable, so the pages
          // offer Retry and Sign out. Nothing is revoked, so a recovery code
          // the server has already spent on this sign-in is not wasted, and
          // nothing shared is touched: not the farm choice (its removal is
          // every other tab's sign-out signal), not the retry keys of
          // ambiguous saves, not the offline shift, not the outbox backoff.
          commitUser(u);
          // A newer explicit refresh already applied this session's list.
          if (
            farmGeneration !== farmRefreshGeneration.current &&
            appliedFarmGeneration.current > farmGeneration
          ) return;
          // No farm is selected until the list loads, and a previous
          // session's farm, X-Farm-Id and cached reads never carry over to
          // this one. Only memory changes; goatfarm.farmId stays for Retry.
          queryClient.cancelQueries();
          queryClient.clear();
          farmsRef.current = [];
          setFarms([]);
          farmIdRef.current = null;
          setFarmIdState(null);
          setCurrentFarmId(null);
          setActiveFarmTimezone(null);
          commitFarmsError("unavailable");
          return;
        }
        if (revokeOnFailure) {
          // Revoke the staged grant before reporting failure. Normal sign-in
          // rotated a refresh cookie; transient tablet setup instead revokes
          // only its exact bearer family without touching that cookie.
          // Fired while the bearer is still installed but never awaited, for
          // the same reason as signOut: a black-holed connection would
          // otherwise hang the login form forever with a live token.
          // A cookie sign-in's revocation is durable like signOut's
          // (security-07): an outage that also blocks this logout leaves a
          // pending marker, so the next launch revokes the new cookie
          // instead of silently restoring a sign-in the form reported as
          // failed.
          if (sessionOnly) {
            void apiFetch("/api/auth/logout-session", { method: "POST" }).catch(() => {
              /* the exact bearer family may already be gone */
            });
          } else {
            void revokeDurably(u.id);
          }
          // The server refused this sign-in's farm list and the session it
          // minted is revoked above: end it like any sign-out. Queued writes
          // (possibly this actor's, kept by an earlier forced logout) survive,
          // as they do every teardown.
          clearSession();
        } else {
          // The reload revoked nothing and its cookie still works; only this
          // tab lets the session go (security-11). Not a session death: the
          // API client ends a session the server rejects for every tab.
          forgetSessionInThisTab();
        }
        if (error !== null && typeof error === "object") {
          failedEstablishmentEpochs.set(error, authSessionEpochValue());
        }
        throw error;
      }
    },
    [applyFarmList, clearSession, commitUser, commitFarmsError, forgetSessionInThisTab, queryClient],
  );

  const signIn = useCallback(
    async (accessToken: string, u: SessionUser, options?: { sessionOnly?: boolean }) => {
      // The sign-in response's Set-Cookie replaced the cookie a pending
      // revocation was meant for (security-07). The API client already
      // cleared it inside the cookie lock when that answer arrived; this is
      // the backstop for an answer it could not read as a session. The
      // cookie-free tablet setup set none, so the old worker's cookie, and
      // its revocation, remain.
      if (!options?.sessionOnly) clearPendingRevocation();
      bootstrapSuperseded.current = true;
      explicitSessionPending.current = true;
      forcedLogout.current = false;
      const establishment = establishSession(accessToken, u, true, options?.sessionOnly);
      const generation = sessionEstablishmentGeneration.current;
      await establishment;
      // Only the current establishment can release its pending render gate.
      // A superseded bootstrap or sign-in must not expose a signed-out shell
      // while the newer session is still discovering its farms.
      if (mounted.current && generation === sessionEstablishmentGeneration.current) {
        explicitSessionPending.current = false;
        setLoading(false);
      }
    },
    [establishSession],
  );

  // Registration owns a module-level singleton in api-client, so it must be
  // paired with a deregistration on EVERY invocation. Keeping it separate from
  // the once-only bootstrap below is what guarantees that.
  useEffect(() => {
    const handleAuthFailure = () => {
      const alreadyClearedEpoch = authSessionEpochValue();
      // Fired when a refresh attempt is rejected (expired/revoked/reused refresh
      // token). One cleanup per logout transition, identical to signOut's, then to the
      // surface-appropriate login — never a retry loop. window.location over a pathname
      // closure: this handler is registered once and must decide from where the failure
      // actually fired. Session death, not an explicit handover: the queued offline
      // writes must survive for redelivery after re-login — the drain never replays
      // them under a different actor.
      if (forcedLogout.current) return;
      forcedLogout.current = true;
      publishCrossTabLogout();
      clearSession(alreadyClearedEpoch);
      router.replace(forcedLogoutDestination(window.location.pathname));
    };
    return setOnAuthFailure(handleAuthFailure);
  }, [clearSession, router]);

  // Cross-tab sync: localStorage storage events fire only in OTHER tabs, which is
  // exactly the audience — a farm switch or a sign-out in one tab previously left every
  // other tab on the stale farm (its next write targeted the previous tenant) or on a
  // dead session.
  useEffect(() => {
    const mirrorLogout = () => {
      if (userRef.current === null || forcedLogout.current) return;
      forcedLogout.current = true;
      clearSession();
      router.replace(forcedLogoutDestination(window.location.pathname));
    };
    const onStorage = (event: StorageEvent) => {
      if (
        event.key === AUTH_EVENT_STORAGE_KEY &&
        event.newValue?.startsWith(AUTH_LOGOUT_EVENT_PREFIX)
      ) {
        mirrorLogout();
        return;
      }
      if (event.key !== FARM_STORAGE_KEY) return;
      if (event.newValue === null) {
        // Another tab tore its session down (clearSession removes the key):
        // mirror the forced-logout cleanup here instead of letting requests
        // 401 one by one against a revoked family. The queue-wipe decision
        // belongs to its original actor/farm; every form of session teardown
        // retains unresolved work, including this mirrored transition.
        mirrorLogout();
        return;
      }
      const revokedId = revokedFarmIdFromStorage(event.newValue);
      if (revokedId !== null) {
        // Another tab discovered this farm was revoked. The session itself is
        // still valid: drop only this tab's selection (and the stale list
        // entry) so the app shell lands on /farm-select — never the teardown
        // a key removal announces. Tabs sitting on a different farm are
        // unaffected.
        if (userRef.current === null) return;
        if (farmIdRef.current !== revokedId) return;
        queryClient.cancelQueries();
        queryClient.clear();
        farmIdRef.current = null;
        setFarmIdState(null);
        setCurrentFarmId(null);
        setActiveFarmTimezone(null);
        const remaining = farmsRef.current.filter(
          (farm) => farm.id !== revokedId,
        );
        farmsRef.current = remaining;
        setFarms(remaining);
        return;
      }
      const stored = Number(event.newValue);
      if (
        Number.isSafeInteger(stored) &&
        stored > 0 &&
        stored !== farmIdRef.current &&
        farmsRef.current.some((farm) => farm.id === stored)
      ) {
        selectFarm(stored);
      }
    };
    let channel: BroadcastChannel | null = null;
    try {
      if (typeof BroadcastChannel !== "undefined") {
        channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL);
        channel.addEventListener("message", (event: MessageEvent<unknown>) => {
          if (
            typeof event.data === "string" &&
            event.data.startsWith(AUTH_LOGOUT_EVENT_PREFIX)
          ) {
            mirrorLogout();
          }
        });
      }
    } catch {
      channel = null;
    }

    let storageAvailable = false;
    try {
      const storage = safeStorage("local");
      if (storage) {
        const probeKey = `${AUTH_EVENT_STORAGE_KEY}.probe`;
        storage.setItem(probeKey, "1");
        storage.removeItem(probeKey);
        storageAvailable = true;
      }
    } catch {
      storageAvailable = false;
    }
    const validateVisibleSession = () => {
      if (document.visibilityState !== "visible" || userRef.current === null) return;
      void apiFetch<SessionUser>("/api/auth/me").catch(() => {
        // Authoritative 401s invoke the registered auth-failure handler;
        // transient/network failures deliberately preserve the session.
      });
    };
    if (!storageAvailable && channel === null) {
      document.addEventListener("visibilitychange", validateVisibleSession);
    }
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("storage", onStorage);
      document.removeEventListener("visibilitychange", validateVisibleSession);
      channel?.close();
    };
  }, [clearSession, router, selectFarm, queryClient]);

  useEffect(() => {
    if (initialRefreshStarted.current) return;
    initialRefreshStarted.current = true;
    (async () => {
      // The cached offline-shift route is deliberately useful without a
      // server session. Release its render gate before touching the network:
      // captive portals and black-holed Wi-Fi often report navigator.onLine
      // as true, and three refresh timeouts must not hide committed duties.
      const releaseOfflineGate = pathname === "/worker/offline";
      if (releaseOfflineGate) setLoading(false);
      try {
        if (readPendingRevocation() !== null) {
          // security-07: an End shift (or any sign-out) the server never
          // answered. The cookie still names that account, so never refresh
          // it: revoke it when online, and stay signed out either way. Not
          // awaited: the PIN pad must not wait on a slow network, and a
          // sign-in form settles the same flight before it posts.
          retryPendingRevocation();
          return;
        }
        // Offline cached pages have no server authentication. Release the
        // loading gate immediately so the bounded shift can be recovered;
        // a refresh timeout must not hide already committed local work.
        if (typeof navigator !== "undefined" && navigator.onLine === false) return;
        // "unavailable" (5xx/408/429/network/non-JSON) is NOT the server saying the
        // session is over — collapsing it into the signed-out path let one transient
        // blip at tab-open sign the operator out of a perfectly valid session. Retry
        // those with a short backoff; only an authoritative "rejected" (or an exhausted
        // retry budget) may land in the signed-out redirect.
        let body: Awaited<ReturnType<typeof refreshSession>> = null;
        for (let attempt = 0; attempt < BOOTSTRAP_REFRESH_ATTEMPTS; attempt += 1) {
          if (bootstrapSuperseded.current) break;
          const outcome = await refreshSessionDetailed();
          if (bootstrapSuperseded.current) break;
          if (outcome.kind === "session") {
            body = outcome.body;
            break;
          }
          if (outcome.kind === "rejected") {
            await endOfflineShift().catch(() => {});
            break;
          }
          if (attempt < BOOTSTRAP_REFRESH_ATTEMPTS - 1) {
            await new Promise((resolve) => window.setTimeout(resolve, 750));
          }
        }
        if (body && mounted.current && !bootstrapSuperseded.current) {
          // A farms failure here must not revoke the refresh family this call
          // just rotated: the user is not watching an error message, so a
          // plain reload has to be able to recover the valid session. A
          // transient one keeps it signed in with the farms unavailable
          // (security-11); a refusal forgets it in this tab only.
          await establishSession(body.access_token, body.user, false);
        }
      } catch {
        // Refresh threw (client-side transport error): stay signed out.
        // loading settles in finally and the redirect effect sends /login.
      } finally {
        // Explicit sign-in or teardown owns its own gate once it supersedes
        // bootstrap, including operations started before this passive effect.
        if (!releaseOfflineGate && !explicitSessionPending.current) setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // security-07: while signed out with a sign-out still pending, finish it
  // as soon as the device is back online or the tablet is picked up again.
  useEffect(() => {
    if (user !== null) return;
    const onOnline = () => retryPendingRevocation();
    const onVisible = () => {
      if (document.visibilityState === "visible") retryPendingRevocation();
    };
    window.addEventListener("online", onOnline);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.removeEventListener("online", onOnline);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [user]);

  useEffect(() => {
    const shouldRedirect =
      !loading &&
      !user &&
      !forcedLogout.current &&
      !PUBLIC_PATHS.includes(pathname);
    if (!shouldRedirect) {
      // The explicit-logout transition has landed once the signed-out user sits on a
      // public path: release the latch so a later client-side Back navigation to a
      // protected route redirects to /login again instead of parking on the app gate's
      // loading skeleton forever (release the latch after each completed logout).
      if (!loading && !user && forcedLogout.current && PUBLIC_PATHS.includes(pathname)) {
        forcedLogout.current = false;
      }
      signedOutRedirectIntent.current = null;
      return;
    }
    const destination = forcedLogoutDestination(pathname);
    const intent = `${pathname}->${destination}`;
    if (signedOutRedirectIntent.current === intent) return;
    signedOutRedirectIntent.current = intent;
    router.replace(destination);
  }, [loading, user, pathname, router]);

  const updateUser = useCallback((u: SessionUser) => {
    // setState after unmount is a React no-op; no mounted re-check needed.
    commitUser(u);
  }, [commitUser]);

  const getFarms = useCallback(() => farmsRef.current, []);
  const getFarmsError = useCallback(() => farmsErrorRef.current, []);

  const value = useMemo(
    () => ({
      user,
      farms,
      farmId,
      farmsError,
      loading,
      selectFarm,
      signIn,
      signOut,
      refreshFarms,
      updateUser,
      getFarms,
      getFarmsError,
    }),
    [
      user, farms, farmId, farmsError, loading, selectFarm, signIn, signOut, refreshFarms,
      updateUser, getFarms, getFarmsError,
    ],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
