"use client";

/**
 * Permission set of the current user on the active farm (drives nav +
 * button visibility, mirroring v1's base.html `perms` checks).
 *
 * `isError`/`error` distinguish "the permissions call failed" from a genuine
 * empty set — pages must render an error state instead of "no access"
 *. `isOwner` mirrors the backend's owner exemption (e.g. owners
 * may verify their own completions,).
 */

import { usePermissionsApiAuthPermissionsGet } from "@/api/generated/endpoints";
import { useAuth } from "@/lib/auth-context";

/** What usePermissions() resolves to — named so PermissionGate (and page
 * content components receiving the same single observer's result) can share
 * the object without re-subscribing a second query observer. */
export type PermissionsState = {
  loading: boolean;
  /** The read answered with a permission set, so `can()` is the account's
   * real grant. False while it loads, while it waits for the network and
   * after it failed: the empty set then is not a denial (ui-bug-02-fu). */
  answered: boolean;
  /** No answer yet and the read is waiting for the network: TanStack Query
   * pauses an offline read (or its retry after a dropped signal) instead of
   * failing it, and `loading` and `isError` are both false meanwhile. */
  waitingForNetwork: boolean;
  isError: boolean;
  error: unknown;
  refetch: ReturnType<typeof usePermissionsApiAuthPermissionsGet>["refetch"];
  isOwner: boolean;
  can: (code: string) => boolean;
};

export function usePermissions(): PermissionsState {
  const { farmId } = useAuth();
  const query = usePermissionsApiAuthPermissionsGet({
    query: { enabled: farmId !== null },
  });
  // TanStack Query retains the last successful data when a background
  // refetch fails. Permissions must fail closed once that error is known;
  // otherwise a revoked/stale grant can keep navigation and actions enabled
  // merely because an older payload is still cached.
  const payload =
    !query.isError && query.data?.status === 200 ? query.data.data : undefined;
  const perms = new Set(payload?.permissions ?? []);
  return {
    // While the auth bootstrap hasn't produced a farm yet the permissions
    // query is disabled — isLoading is false with an EMPTY set. Treating
    // that window as "loaded" let every page flash "You don't have access"
    // for a beat before the real answer arrived.
    loading: query.isLoading || farmId === null,
    answered: payload !== undefined,
    waitingForNetwork: query.isPending && query.fetchStatus === "paused",
    isError: query.isError,
    error: query.error,
    refetch: query.refetch,
    isOwner: payload?.is_owner ?? false,
    can: (code: string) => perms.has(code),
  };
}
